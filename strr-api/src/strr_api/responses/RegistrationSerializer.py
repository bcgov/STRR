"""
Registration response objects.
"""

import re
from datetime import date, datetime, timezone
from typing import Any, Optional

from strr_api.enums.enum import RegistrationStatus, RegistrationType
from strr_api.models import Address, Application, Contact, Platform, PropertyManager, Registration, StrataHotel


def _drop_nulls(value: Any) -> Any:
    """Recursively remove None-valued keys from dicts (and dicts nested in lists).

    The registration JSON schemas declare optional fields as non-nullable (e.g. {"type": "string"}), and the
    host UI posts the GET /registrations/{id} payload back for renewals, so optional fields must be omitted
    rather than emitted as null. The query API (OAS) instead requires these keys present and nullable, which is
    why the shared helpers emit the full shape and only the internal serializer strips nulls.
    """
    if isinstance(value, dict):
        return {k: _drop_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_drop_nulls(v) for v in value]
    return value


class RegistrationSerializer:
    """Registration response serializer."""

    HOST_STATUSES = {
        RegistrationStatus.ACTIVE: "Registered",
        RegistrationStatus.EXPIRED: "Expired",
        RegistrationStatus.SUSPENDED: "Suspended",
        RegistrationStatus.CANCELLED: "Cancelled",
    }

    HOST_ACTIONS = {
        RegistrationStatus.EXPIRED: ["REAPPLY"],
    }

    EXAMINER_STATUSES = {
        RegistrationStatus.ACTIVE: "Registered",
        RegistrationStatus.EXPIRED: "Expired",
        RegistrationStatus.SUSPENDED: "Suspended",
        RegistrationStatus.CANCELLED: "Cancelled",
    }

    EXAMINER_ACTIONS = {
        RegistrationStatus.ACTIVE: ["APPROVE", "SUSPEND", "CANCEL", "SET_ASIDE"],
        RegistrationStatus.SUSPENDED: ["REINSTATE", "CANCEL", "SET_ASIDE"],
        RegistrationStatus.CANCELLED: ["SET_ASIDE"],
        RegistrationStatus.EXPIRED: [],
    }

    @classmethod
    def serialize(cls, registration: Registration, applications: Optional[list[Application]] = None):
        """Return a Registration object from a database model."""
        has_failure = bool(getattr(registration, "has_email_delivery_failure", False))
        registration_data = {
            "id": registration.id,
            "user_id": registration.user_id,
            "sbc_account_id": registration.sbc_account_id,
            "registrationType": registration.registration_type,
            "updatedDate": registration.updated_date.isoformat(),
            "cancelledDate": registration.cancelled_date.isoformat() if registration.cancelled_date else None,
            "startDate": registration.start_date.isoformat() if registration.start_date else None,
            "expiryDate": registration.expiry_date.isoformat() if registration.expiry_date else None,
            "status": registration.status.name,
            "registrationNumber": registration.registration_number,
            "nocStatus": registration.noc_status.name if registration.noc_status else None,
            "provisionalExtensionApplied": registration.provisional_extension_applied,
            "hasEmailDeliveryFailure": has_failure,
            "has_email_delivery_failure": has_failure,
        }

        if registration.noc_status and registration.nocs:
            latest_noc = max(registration.nocs, key=lambda noc: noc.start_date)
            registration_data["nocStartDate"] = latest_noc.start_date.isoformat()
            registration_data["nocEndDate"] = latest_noc.end_date.isoformat()
            registration_data["nocSentDate"] = latest_noc.creation_date.isoformat()

        if registration.conditionsOfApproval:
            registration_data["conditionsOfApproval"] = {
                "predefinedConditions": registration.conditionsOfApproval.preapproved_conditions,
                "customConditions": registration.conditionsOfApproval.custom_conditions,
                "minBookingDays": registration.conditionsOfApproval.minBookingDays,
            }

        # Include snapshot details
        if registration.snapshots:
            registration_data["snapshots"] = [
                {
                    "id": snapshot.id,
                    "version": snapshot.version,
                    "snapshotDateTime": snapshot.snapshot_datetime.isoformat() if snapshot.snapshot_datetime else None,
                    "snapshotEndpoint": f"/registrations/{registration.id}/snapshots/{snapshot.id}",
                }
                for snapshot in sorted(registration.snapshots, key=lambda s: s.version, reverse=True)
            ]

        RegistrationSerializer._populate_header_data(registration_data, registration, applications=applications)

        documents = []
        if registration.documents:
            for doc in registration.documents:
                # Use added_on when set, otherwise document upload time from documents.created
                added_on_value = doc.added_on if doc.added_on is not None else getattr(doc, "created", None)
                documents.append(
                    {
                        "fileKey": doc.path,
                        "fileName": doc.file_name,
                        "fileType": doc.file_type,
                        "documentType": doc.document_type,
                        "addedOn": added_on_value.isoformat() if added_on_value else None,
                    }
                )
        registration_data["documents"] = documents

        details: dict[str, Any] = {}
        if registration.registration_type == RegistrationType.HOST.value:
            RegistrationSerializer.populate_host_registration_details(details, registration, applications=applications)

        elif registration.registration_type == RegistrationType.PLATFORM.value:
            RegistrationSerializer.populate_platform_registration_details(details, registration)

        elif registration.registration_type == RegistrationType.STRATA_HOTEL.value:
            RegistrationSerializer.populate_strata_hotel_registration_details(details, registration)

        # Keep top-level sections (e.g. secondaryContact: null) but omit null optional fields inside them.
        registration_data.update({k: _drop_nulls(v) for k, v in details.items()})
        return registration_data

    @classmethod
    def _populate_header_data(
        cls,
        registration_data: dict,
        registration: Registration,
        applications: Optional[list[Application]] = None,
    ):
        """Populates header data into response object."""
        has_failure = bool(
            registration_data.get(
                "hasEmailDeliveryFailure",
                getattr(registration, "has_email_delivery_failure", False),
            )
        )
        registration_data["header"] = {}
        registration_data["header"]["isSetAside"] = registration.is_set_aside
        registration_data["header"]["hasEmailDeliveryFailure"] = has_failure
        registration_data["header"]["has_email_delivery_failure"] = has_failure
        registration_data["header"]["hostStatus"] = RegistrationSerializer.HOST_STATUSES.get(
            registration.status, registration.status.name
        )
        registration_data["header"]["hostActions"] = RegistrationSerializer.HOST_ACTIONS.get(registration.status, [])
        registration_data["header"]["examinerStatus"] = RegistrationSerializer.EXAMINER_STATUSES.get(
            registration.status, registration.status.name
        )
        registration_data["header"]["examinerActions"] = cls._get_examiner_actions(registration)
        registration_data["header"]["assignee"] = cls._get_user_info(registration.reviewer_id, registration.reviewer)
        registration_data["header"]["decider"] = cls._get_user_info(registration.decider_id, registration.decider)
        cls._populate_applications(registration_data, registration, applications=applications)

    @classmethod
    def _get_examiner_actions(cls, registration: Registration) -> list:
        """Get examiner actions based on registration state."""
        if registration.is_set_aside:
            return ["APPROVE", "CANCEL"]

        base_actions = RegistrationSerializer.EXAMINER_ACTIONS.get(registration.status, [])
        if registration.status == RegistrationStatus.ACTIVE and not registration.noc_status:
            base_actions = base_actions + ["SEND_NOC"]

        if registration.noc_status:
            return ["APPROVE", "CANCEL", "SUSPEND"]

        return base_actions

    @classmethod
    def _get_user_info(cls, user_id: int, user) -> dict:
        """Get user information for display."""
        user_info = {}
        if user_id and user:
            user_info["username"] = user.username
            display_name_parts = []
            if user.firstname:
                display_name_parts.append(user.firstname)
            if user.lastname:
                display_name_parts.append(user.lastname)
            user_info["displayName"] = " ".join(display_name_parts)
        return user_info

    @classmethod
    def _populate_applications(
        cls,
        registration_data: dict,
        registration: Registration,
        applications: Optional[list[Application]] = None,
    ):
        """Populate applications data."""
        if applications is None:
            applications = Application.get_all_by_registration_id(registration.id)
        if not applications:
            return

        sorted_applications = sorted(applications, key=lambda app: app.application_date, reverse=True)
        registration_data["header"]["applications"] = []

        for application in sorted_applications:
            organization_name = None
            if registration_json := application.application_json.get("registration"):
                if str_requirements := registration_json.get("strRequirements"):
                    organization_name = str_requirements.get("organizationNm")

            application_data = {
                "applicationNumber": application.application_number,
                "applicationDateTime": application.application_date.isoformat(),
                "applicationType": application.type,
                "applicationStatus": application.status,
                "organizationName": organization_name,
            }
            application_data["assignee"] = cls._get_user_info(application.reviewer_id, application.reviewer)
            application_data["decider"] = cls._get_user_info(application.decider_id, application.decider)
            registration_data["header"]["applications"].append(application_data)

    @classmethod
    def populate_strata_hotel_registration_details(cls, registration_data: dict, registration: Registration):
        """Populates strata hotel registration details into response object."""
        strata_hotel: StrataHotel = registration.strata_hotel_registration.strata_hotel
        registration_data["businessDetails"] = cls._serialize_query_business_details(strata_hotel)
        registration_data["strataHotelRepresentatives"] = [
            cls._serialize_person_contact(representative.contact) for representative in strata_hotel.representatives
        ]
        buildings = [cls._serialize_mailing_address(building.address) for building in strata_hotel.buildings]
        registration_data["strataHotelDetails"] = {
            "brand": {"name": strata_hotel.brand_name, "website": strata_hotel.website},
            "location": cls._serialize_mailing_address(strata_hotel.location),
            "numberOfUnits": strata_hotel.number_of_units,
            "category": strata_hotel.category,
            "buildings": buildings,
            "unitListings": strata_hotel.unit_listings,
        }

    @classmethod
    def populate_platform_registration_details(cls, registration_data: dict, registration: Registration):
        """Populates platform registration details into response object."""
        platform: Platform = registration.platform_registration.platform
        business_details = cls._serialize_query_business_details(platform)
        if business_details:
            business_details["consumerProtectionBCLicenceNumber"] = platform.cpbc_licence_number
            business_details["noticeOfNonComplianceEmail"] = platform.primary_non_compliance_notice_email
            business_details["noticeOfNonComplianceOptionalEmail"] = platform.secondary_non_compliance_notice_email
            business_details["takeDownRequestEmail"] = platform.primary_take_down_request_email
            business_details["takeDownRequestOptionalEmail"] = platform.secondary_take_down_request_email
        registration_data["businessDetails"] = business_details

        registration_data["platformRepresentatives"] = [
            cls._serialize_person_contact(representative.contact) for representative in platform.representatives
        ]
        platform_brands = [{"name": brand.name, "website": brand.website} for brand in platform.brands]
        registration_data["platformDetails"] = {"brands": platform_brands, "listingSize": platform.listing_size}

    @classmethod
    def _get_override_value(cls, registration_json: dict, path: str, default_value):
        """
        Get value from registration_json if it exists (as an override), otherwise use default_value.
        Path uses dot notation (e.g., "primaryContact.emailAddress").
        """
        if not registration_json:
            return default_value

        keys = path.split(".")
        value = registration_json
        for key in keys:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return default_value
        return value

    @classmethod
    def populate_host_registration_details(
        cls,
        registration_data: dict,
        registration: Registration,
        applications: Optional[list[Application]] = None,
    ):
        """Populates host registration details into response object."""
        contacts = registration.rental_property.contacts or []
        primary_property_contact = next(
            (x for x in contacts if x.is_primary is True), contacts[0] if contacts else None
        )
        secondary_property_contact = next((x for x in contacts if x.is_primary is False), None)
        registration_json = registration.registration_json or {}

        registration_data["primaryContact"] = cls._serialize_query_host_contact(
            primary_property_contact, reg_json=registration_json, include_pii=True, is_primary=True
        )
        registration_data["secondaryContact"] = cls._serialize_query_host_contact(
            secondary_property_contact, reg_json=registration_json, include_pii=True, is_primary=False
        )
        registration_data["unitAddress"] = cls._serialize_unit_address(registration.rental_property)

        str_requirements = cls.get_str_requirements_from_application(registration, applications=applications)
        rental_prop = registration.rental_property
        jurisdiction = rental_prop.jurisdiction or (
            str_requirements.get("organizationNm") if str_requirements else None
        )

        registration_data["unitDetails"] = cls._unit_details_for_host(rental_prop, jurisdiction)

        if str_requirements:
            registration_data["strRequirements"] = str_requirements

        registration_data["listingDetails"] = [
            {"url": platform.url} for platform in registration.rental_property.property_listings
        ]

        if property_manager := registration.rental_property.property_manager:
            cls._populate_property_manager_details(registration_data, registration, property_manager, registration_json)

    @classmethod
    def _populate_property_manager_details(
        cls,
        registration_data: dict,
        registration: Registration,
        property_manager: PropertyManager,
        registration_json: dict,
    ):
        """Populate property manager details into host registration response."""
        primary_contact = property_manager.primary_contact
        contact_dict = cls._build_primary_contact_dict(primary_contact)
        is_business_pm = property_manager.property_manager_type == PropertyManager.PropertyManagerType.BUSINESS
        email_override_path = (
            "propertyManager.business.primaryContact.emailAddress"
            if is_business_pm
            else "propertyManager.contact.emailAddress"
        )
        contact_dict["emailAddress"] = cls._get_override_value(
            registration_json,
            email_override_path,
            contact_dict.get("emailAddress"),
        )

        if is_business_pm:
            registration_data["propertyManager"] = {
                "business": {
                    "legalName": property_manager.business_legal_name,
                    "businessNumber": property_manager.business_number,
                    "mailingAddress": cls._serialize_mailing_address(property_manager.business_mailing_address),
                    "primaryContact": contact_dict,
                }
            }
        else:
            registration_data["propertyManager"] = {"contact": contact_dict}
            if primary_contact and primary_contact.address:
                registration_data["propertyManager"]["contact"]["mailingAddress"] = cls._serialize_mailing_address(
                    primary_contact.address
                )

        registration_data["propertyManager"]["propertyManagerType"] = property_manager.property_manager_type
        registration_data["propertyManager"]["initiatedByPropertyManager"] = cls._get_initiated_by_property_manager(
            registration
        )

    @classmethod
    def _unit_details_for_host(cls, rental, jurisdiction: Optional[str]) -> dict[str, Any]:
        """Serialize complete host unit details shared across detail and query serializers."""
        prop_type = rental.property_type
        return {
            "propertyType": prop_type.name if hasattr(prop_type, "name") else prop_type,
            **cls._base_unit_details(rental, jurisdiction),
            "ownershipType": cls._enum_val(rental.ownership_type),
            "rentalUnitSpaceType": cls._enum_val(rental.space_type),
            "hostResidence": cls._enum_val(rental.host_residence),
            "isUnitOnPrincipalResidenceProperty": rental.is_unit_on_principal_residence_property,
            "numberOfRoomsForRent": rental.number_of_rooms_for_rent,
        }

    @classmethod
    def _base_unit_details(cls, rental, jurisdiction: Optional[str]) -> dict[str, Any]:
        """Optional unit detail fields shared by the host and query serializers (always emitted; nullable)."""
        bl_exp = rental.local_business_licence_expiry_date
        return {
            "parcelIdentifier": rental.parcel_identifier,
            "businessLicense": rental.local_business_licence,
            "businessLicenseExpiryDate": bl_exp.strftime("%Y-%m-%d") if bl_exp else None,
            "blExemptReason": rental.bl_exempt_reason,
            "strataHotelRegistrationNumber": rental.strata_hotel_registration_number,
            "prExemptReason": cls._enum_val(rental.pr_exempt_reason),
            "strataHotelCategory": cls._enum_val(rental.strata_hotel_category),
            "jurisdiction": jurisdiction,
            "prRequired": rental.pr_required,
            "blRequired": rental.bl_required,
            "rentalUnitSetupOption": cls._enum_val(rental.rental_space_option),
            "hostType": cls._enum_val(rental.host_type),
        }

    @classmethod
    def _get_initiated_by_property_manager(cls, registration: Registration) -> bool | None:
        """Get initiatedByPropertyManager from registration_json (populated at create/renewal and by backfiller)."""
        reg_json = registration.registration_json or {}
        pm = reg_json.get("propertyManager") or {}
        if isinstance(pm, dict) and "initiatedByPropertyManager" in pm:
            return bool(pm["initiatedByPropertyManager"])
        if registration.registration_number and registration.registration_number.startswith("PM"):
            return True
        return None

    @classmethod
    def _build_primary_contact_dict(cls, primary_contact) -> dict:
        """Build a dictionary of primary contact information, handling None safely."""
        person = cls._serialize_person_contact(primary_contact)
        if person:
            person.pop("jobTitle", None)
            return person
        return dict.fromkeys(
            (
                "firstName",
                "lastName",
                "middleName",
                "preferredName",
                "phoneNumber",
                "phoneCountryCode",
                "extension",
                "faxNumber",
                "emailAddress",
            )
        )

    @classmethod
    def get_jurisdiction_from_application(cls, registration: Registration) -> Optional[str]:
        """Returns the jurisdiction of a registration."""
        if registration.rental_property.jurisdiction:
            return registration.rental_property.jurisdiction
        str_req = cls.get_str_requirements_from_application(registration)
        return str_req.get("organizationNm") if str_req else None

    @classmethod
    def get_str_requirements_from_application(
        cls,
        registration: Registration,
        applications: Optional[list[Application]] = None,
    ) -> Optional[dict]:
        """Returns the strRequirements from the most recent application."""
        if applications is not None:
            if not applications:
                return None
            latest_application = max(applications, key=lambda app: app.application_date)
        else:
            latest_application = (
                Application.query.filter_by(registration_id=registration.id)
                .order_by(Application.application_date.desc())
                .first()
            )
        if not latest_application or not latest_application.application_json:
            return None
        return latest_application.application_json.get("registration", {}).get("strRequirements", {})

    @classmethod
    def serialize_for_query(
        cls,
        registration: Registration,
        include_pii: bool = False,
        effective_updated_date: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Serialize a registration into an OpenAPI-compliant query snapshot."""
        reg_type = cls._enum_val(registration.registration_type)
        effective_updated = effective_updated_date or registration.updated_date
        snapshot: dict[str, Any] = {
            "registrationId": registration.id,
            "registrationNumber": registration.registration_number,
            "registrationType": reg_type,
            "status": cls._enum_val(registration.status),
            "startDate": cls._to_iso_z(registration.start_date),
            "expiryDate": cls._to_iso_z(registration.expiry_date),
            "updatedDate": cls._to_iso_z(effective_updated),
            "cancelledDate": cls._to_iso_z(registration.cancelled_date),
        }

        if reg_type == RegistrationType.HOST.value:
            cls._populate_query_host(snapshot, registration, include_pii)
        elif reg_type == RegistrationType.PLATFORM.value:
            if registration.platform_registration and registration.platform_registration.platform:
                cls.populate_platform_registration_details(snapshot, registration)
        elif reg_type == RegistrationType.STRATA_HOTEL.value:
            if registration.strata_hotel_registration and registration.strata_hotel_registration.strata_hotel:
                cls.populate_strata_hotel_registration_details(snapshot, registration)
                snapshot["strataHotelDetails"]["unitListings"] = cls._normalize_unit_listings(
                    snapshot["strataHotelDetails"].get("unitListings")
                )

        return snapshot

    @classmethod
    def _populate_query_host(cls, snapshot: dict[str, Any], reg: Registration, include_pii: bool):
        rental = reg.rental_property
        if not rental:
            return

        contacts = rental.contacts or []
        primary_c = next((c for c in contacts if c.is_primary is True), contacts[0] if contacts else None)
        secondary_c = next((c for c in contacts if c.is_primary is False), None)

        snapshot["primaryContact"] = cls._serialize_query_host_contact(
            primary_c, include_pii=include_pii, is_primary=True
        )
        snapshot["secondaryContact"] = cls._serialize_query_host_contact(secondary_c, is_primary=False)
        snapshot["unitAddress"] = cls._serialize_unit_address(rental)

        reg_json = reg.registration_json or {}
        str_req = reg_json.get("strRequirements") if isinstance(reg_json, dict) else None
        if not isinstance(str_req, dict) or not str_req:
            str_req = None
        app_jurisdiction = str_req.get("organizationNm") if str_req else None

        snapshot["unitDetails"] = cls._unit_details_for_host(rental, rental.jurisdiction or app_jurisdiction)
        snapshot["strRequirements"] = (
            {
                "organizationNm": str_req.get("organizationNm"),
                "isPrincipalResidenceRequired": str_req.get("isPrincipalResidenceRequired"),
                "isBusinessLicenceRequired": str_req.get("isBusinessLicenceRequired"),
                "isStrProhibited": str_req.get("isStrProhibited"),
                "isStraaExempt": str_req.get("isStraaExempt"),
            }
            if str_req
            else None
        )
        snapshot["propertyManager"] = cls._serialize_query_property_manager(rental.property_manager, reg)

    @classmethod
    def _serialize_unit_address(cls, rental) -> dict[str, Any]:
        """Serialize rental property unit address."""
        addr = rental.address if rental else None
        return {
            "streetNumber": getattr(addr, "street_number", None),
            "streetName": getattr(addr, "street_address", None),
            "city": getattr(addr, "city", None),
            "postalCode": getattr(addr, "postal_code", None),
            "province": getattr(addr, "province", None),
            "country": getattr(addr, "country", None),
            "unitNumber": getattr(addr, "unit_number", None),
            "addressLineTwo": getattr(addr, "street_address_additional", None),
            "locationDescription": getattr(addr, "location_description", None),
            "nickname": getattr(rental, "nickname", None),
        }

    @classmethod
    def _serialize_query_business_details(cls, entity: Any) -> dict[str, Any]:
        """Serialize shared business details for platform and strata hotel."""
        attorney = None
        if getattr(entity, "registered_office_attorney_mailing_address_id", None):
            attorney = {
                "attorneyName": entity.attorney_name,
                "mailingAddress": cls._serialize_mailing_address(entity.registered_office_attorney_mailing_address),
            }
        return {
            "legalName": entity.legal_name,
            "homeJurisdiction": entity.home_jurisdiction,
            "businessNumber": entity.business_number,
            "mailingAddress": cls._serialize_mailing_address(entity.mailingAddress),
            "registeredOfficeOrAttorneyForServiceDetails": attorney,
        }

    @classmethod
    def _host_contact_pii_fields(cls, c: Optional[Contact], include_pii: bool) -> dict[str, Any]:
        """Extract PII and business fields for host contact query serialization."""
        if not c:
            return {"dateOfBirth": None, "socialInsuranceNumber": None, "businessNumber": None}
        dob = c.date_of_birth.strftime("%Y-%m-%d") if include_pii and c.date_of_birth else None
        sin = c.social_insurance_number if include_pii else None
        return {
            "dateOfBirth": dob,
            "socialInsuranceNumber": sin,
            "businessNumber": c.business_number,
        }

    @classmethod
    def _serialize_query_host_contact(
        cls, prop_contact, reg_json: Optional[dict] = None, include_pii: bool = False, is_primary: bool = True
    ) -> Optional[dict[str, Any]]:
        """Serialize primary or secondary host contact reusing person contact fields."""
        if not prop_contact:
            return None
        c = prop_contact.contact
        person = cls._serialize_person_contact(c) or {}
        person.pop("jobTitle", None)
        override_path = "primaryContact.emailAddress" if is_primary else "secondaryContact.emailAddress"

        data = {
            "contactType": cls._enum_val(prop_contact.contact_type) or "INDIVIDUAL",
            **person,
            "emailAddress": cls._get_override_value(reg_json, override_path, c.email if c else None),
            "mailingAddress": cls._serialize_mailing_address(c.address if c else None),
        }
        if is_primary or include_pii:
            data.update(cls._host_contact_pii_fields(c, include_pii))
        if is_primary:
            data["businessLegalName"] = prop_contact.business_legal_name
        return data

    @classmethod
    def _serialize_query_property_manager(
        cls, pm: Optional[PropertyManager], reg: Registration
    ) -> Optional[dict[str, Any]]:
        """Serialize property manager using single flat representation."""
        if not pm:
            return None
        pm_type = cls._enum_val(pm.property_manager_type) or "INDIVIDUAL"
        is_biz = pm_type == "BUSINESS"
        c = pm.primary_contact
        contact = cls._serialize_person_contact(c) or dict.fromkeys(
            (
                "firstName",
                "middleName",
                "lastName",
                "preferredName",
                "jobTitle",
                "emailAddress",
                "phoneNumber",
                "phoneCountryCode",
                "extension",
                "faxNumber",
            )
        )
        if is_biz:
            mailing_addr = pm.business_mailing_address
        elif c:
            mailing_addr = c.address
        else:
            mailing_addr = None

        return {
            "propertyManagerType": pm_type,
            "initiatedByPropertyManager": cls._get_initiated_by_property_manager(reg),
            "mailingAddress": cls._serialize_mailing_address(mailing_addr),
            "contact": contact,
            "businessLegalName": pm.business_legal_name if is_biz else None,
            "businessNumber": pm.business_number if is_biz else None,
        }

    @classmethod
    def _serialize_mailing_address(cls, addr: Optional[Address]) -> Optional[dict[str, Any]]:
        """Serialize Address model to MailingAddress dictionary."""
        if not addr:
            return None
        return {
            "address": addr.street_address,
            "city": addr.city,
            "province": addr.province,
            "postalCode": addr.postal_code,
            "country": addr.country,
            "addressLineTwo": addr.street_address_additional,
            "locationDescription": addr.location_description,
        }

    @classmethod
    def _serialize_person_contact(cls, c: Optional[Contact]) -> Optional[dict[str, Any]]:
        """Serialize Contact model to PersonContact dictionary."""
        if not c:
            return None
        return {
            "firstName": c.firstname,
            "lastName": c.lastname,
            "emailAddress": c.email,
            "phoneNumber": c.phone_number,
            "middleName": c.middlename,
            "preferredName": c.preferredname,
            "jobTitle": c.job_title,
            "phoneCountryCode": c.phone_country_code,
            "extension": c.phone_extension,
            "faxNumber": c.fax_number,
        }

    @classmethod
    def _normalize_unit_listings(cls, raw: Any) -> Optional[dict[str, Any]]:
        """Normalize and sanitize strata hotel unit listings."""
        if not isinstance(raw, dict):
            return None

        def clean(val: Any) -> list[str]:
            if not val:
                return []
            items = val if isinstance(val, (list, tuple)) else [val]
            return [t.strip() for item in items for t in re.split(r"[\r\n,]+", str(item)) if t.strip()]

        return {"primary": clean(raw.get("primary")), "additional": [clean(u) for u in (raw.get("additional") or [])]}

    @staticmethod
    def _enum_val(val: Any) -> Optional[str]:
        return getattr(val, "value", getattr(val, "name", str(val))) if val is not None else None

    @staticmethod
    def to_iso_z(dt: Optional[datetime | date]) -> Optional[str]:
        """Format a date or datetime as ISO-8601 UTC string with trailing Z (treating naive datetimes as UTC)."""
        if not dt:
            return None
        if isinstance(dt, datetime):
            aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
            return aware.isoformat().replace("+00:00", "Z")
        return dt.strftime("%Y-%m-%d")

    @classmethod
    def _to_iso_z(cls, dt: Optional[datetime | date]) -> Optional[str]:
        return cls.to_iso_z(dt)
