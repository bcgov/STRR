# Copyright © 2024 Province of British Columbia
#
# Licensed under the BSD 3 Clause License, (the "License");
# you may not use this file except in compliance with the License.
# The template for the license can be found here
#    https://opensource.org/license/bsd-3-clause/
#
# Redistribution and use in source and binary forms,
# with or without modification, are permitted provided that the
# following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its contributors
#    may be used to endorse or promote products derived from this software
#    without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS “AS IS”
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
# THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.
# pylint: disable=R0913
# pylint: disable=E1102
# pylint: disable=R0917
# pylint: disable=C0302
# pylint: disable=R0904
# pylint: disable=too-many-locals
"""Manages registration model interactions."""

import base64
import hashlib
import hmac
import json
import logging
import random
import re
import traceback
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
from time import perf_counter
from typing import Any, Optional

from dateutil import parser
from dateutil.relativedelta import relativedelta
from flask import current_app, render_template
from sqlalchemy import and_, func, or_, select, text, union_all
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import flag_modified
from weasyprint import HTML

from strr_api.enums.enum import (
    ApplicationType,
    OAuthScope,
    RegistrationNocStatus,
    RegistrationSortBy,
    RegistrationStatus,
    RegistrationType,
)
from strr_api.exceptions import JurisdictionUpdateException, ValidationException
from strr_api.models import (
    Address,
    Certificate,
    ConditionsOfApproval,
    Contact,
    Document,
    Events,
    Platform,
    PlatformBrand,
    PlatformRegistration,
    PlatformRepresentative,
    PropertyContact,
    PropertyListing,
    PropertyManager,
    Registration,
    RegistrationNoticeOfConsideration,
    RentalProperty,
    StrataHotel,
    StrataHotelBuilding,
    StrataHotelRegistration,
    StrataHotelRepresentative,
    User,
    db,
)
from strr_api.models.base_model import utcnow_naive
from strr_api.models.dataclass import RegistrationSearch
from strr_api.requests import RegistrationRequest
from strr_api.responses import RegistrationSerializer
from strr_api.services.email_service import EmailService
from strr_api.services.events_service import EventsService
from strr_api.services.gcp_storage_service import GCPStorageService
from strr_api.services.snapshot_service import SnapshotService
from strr_api.services.user_service import UserService
from strr_api.utils.date_util import DateUtil

logger = logging.getLogger("api")

REGISTRATION_STATES_STAFF_ACTION = [
    RegistrationStatus.ACTIVE.value,
    RegistrationStatus.SUSPENDED.value,
    RegistrationStatus.CANCELLED.value,
]

# Registration statuses where an examiner is allowed to assign/unassign themselves
# and update the STR unit address. EXPIRED is included so that staff can still
# intervene on expired registrations (correct an address to unblock renewals).
REGISTRATION_STATES_STAFF_ASSIGNABLE = [
    RegistrationStatus.ACTIVE.value,
    RegistrationStatus.SUSPENDED.value,
    RegistrationStatus.CANCELLED.value,
    RegistrationStatus.EXPIRED.value,
]

REG_NUM_REGEX = re.compile(r"^[A-Z0-9-]{3,30}$", re.IGNORECASE)
DEFAULT_PAGE_LIMIT = 100
MAX_PAGE_LIMIT = 500
CURSOR_VERSION = 1
CURSOR_TTL_DAYS = 7
INVALID_CURSOR_POSITION_MSG = "Invalid cursor position payload."


class RegistrationService:
    """Service to save and load registration details from the database."""

    @classmethod
    def validate_user_is_assignee(cls, user: User, registration: Registration) -> bool:
        """Validate that the current user is the assignee for the registration."""
        if not UserService.is_strr_staff_or_system():
            return False
        return registration.reviewer_id == user.id

    @classmethod
    def create_registration(cls, user_id, sbc_account_id, registration_request: dict):
        """Creates registration from an application."""
        application_type = registration_request.get("header", {}).get("applicationType")
        registration_details = registration_request.get("registration")
        registration_type = registration_details.get("registrationType")
        if application_type == ApplicationType.RENEWAL.value:
            return cls._process_renewal_request(registration_details, registration_request, registration_type)
        else:
            return cls._process_registration_request(
                user_id, sbc_account_id, registration_request, registration_details, registration_type
            )

    @classmethod
    def process_renewal_application(cls, registration_request: dict) -> Registration:
        """Process a renewal registration payload and persist updates to the existing registration."""
        registration_details = registration_request.get("registration")
        registration_type = registration_details.get("registrationType") if registration_details else None
        return cls._process_renewal_request(registration_details, registration_request, registration_type)

    @classmethod
    def is_registration_expired(cls, registration: Registration) -> bool:
        """True if registration expiry date (calendar day) is before today. Date-only comparison."""
        now = datetime.now(timezone.utc)
        expiry = registration.expiry_date
        if expiry.tzinfo is None:
            expiry_utc = expiry.replace(tzinfo=timezone.utc)
        else:
            expiry_utc = expiry.astimezone(timezone.utc)
        return expiry_utc.date() < now.date()

    @classmethod
    def compute_renewal_expiry_date(cls, registration: Registration):
        """
        Return the new expiry date for a renewal: TODAY + 365 days if registration is already
        expired (expiry date in the past), otherwise current expiry + 365 days.
        Uses date-only comparison so 'expired' is unambiguous across timezones.
        """
        now = datetime.now(timezone.utc)
        expiry = registration.expiry_date
        if expiry.tzinfo is None:
            expiry_utc = expiry.replace(tzinfo=timezone.utc)
        else:
            expiry_utc = expiry.astimezone(timezone.utc)
        today_utc = now.date()
        expiry_date_only = expiry_utc.date()
        if expiry_date_only < today_utc:
            # Expired: new expiry = TODAY + 365 days (end of day), so "days left" shows 365
            new_expiry = (now + timedelta(days=365)).replace(hour=23, minute=59, second=59, microsecond=0)
        else:
            # Not expired: extend from current expiry
            new_expiry = registration.expiry_date + relativedelta(years=1)
        if expiry.tzinfo is None:
            return new_expiry.replace(tzinfo=None) if new_expiry.tzinfo else new_expiry
        return new_expiry.astimezone(expiry.tzinfo) if new_expiry.tzinfo else new_expiry.replace(tzinfo=expiry.tzinfo)

    @classmethod
    def apply_renewal_expiry(cls, registration: Registration) -> None:
        """Set registration expiry and status for a renewal (when only updating existing record)."""
        registration.expiry_date = cls.compute_renewal_expiry_date(registration)
        registration.status = RegistrationStatus.ACTIVE

    @classmethod
    def _process_renewal_request(cls, registration_details, registration_request, registration_type):
        registration = RegistrationService.get_registration_by_id(
            registration_request.get("header", {}).get("registrationId")
        )
        SnapshotService.snapshot_registration(registration)
        registration.expiry_date = cls.compute_renewal_expiry_date(registration)
        registration.status = RegistrationStatus.ACTIVE
        for doc in registration_details.get("documents", []):
            document = Document(
                file_name=doc.get("fileName"),
                file_type=doc.get("fileType"),
                path=doc.get("fileKey"),
                document_type=doc.get("documentType"),
                added_on=doc.get("uploadDate") or doc.get("addedOn"),
            )
            registration.documents.append(document)
        if registration_type == RegistrationType.HOST.value:
            # registration.rental_property.delete()
            registration.rental_property = cls._create_host_registration(registration_request)
        elif registration_type == RegistrationType.PLATFORM.value:
            # registration.platform_registration.delete()
            registration.platform_registration = cls._create_platform_registration(registration_request)
        elif registration_type == RegistrationType.STRATA_HOTEL.value:
            # registration.strata_hotel_registration.delete()
            registration.strata_hotel_registration = cls._create_strata_hotel_registration(registration_request)
        registration.registration_json = cls._enrich_registration_json(registration_details, registration)
        registration.save()
        return registration

    @classmethod
    def _process_registration_request(
        cls,
        user_id,
        sbc_account_id,
        registration_request,
        registration_details,
        registration_type,
    ):
        start_date = datetime.combine(datetime.now(), time(8, 0, 0))
        expiry_date = datetime.combine(start_date + relativedelta(years=1) - relativedelta(days=1), time(23, 59, 59))
        registration_number = RegistrationService._get_registration_number(registration_details)
        registration = Registration(
            user_id=user_id,
            sbc_account_id=sbc_account_id,
            status=RegistrationStatus.ACTIVE,
            registration_number=registration_number,
            start_date=start_date,
            expiry_date=expiry_date,
            registration_type=registration_type,
            registration_json=registration_details,
        )

        documents = []
        for doc in registration_details.get("documents", []):
            document = Document(
                file_name=doc.get("fileName"),
                file_type=doc.get("fileType"),
                path=doc.get("fileKey"),
                document_type=doc.get("documentType"),
                added_on=doc.get("uploadDate") or doc.get("addedOn"),
            )
            documents.append(document)
        if documents:
            registration.documents = documents

        if registration_type == RegistrationType.HOST.value:
            registration.rental_property = cls._create_host_registration(registration_request)
        elif registration_type == RegistrationType.PLATFORM.value:
            registration.platform_registration = cls._create_platform_registration(registration_request)
        elif registration_type == RegistrationType.STRATA_HOTEL.value:
            registration.strata_hotel_registration = cls._create_strata_hotel_registration(registration_request)

        registration.registration_json = cls._enrich_registration_json(registration_details, registration)
        registration.save()
        return registration

    @classmethod
    def _enrich_registration_json(cls, registration_request: dict, registration: Registration) -> dict:
        """Enrich registration_json with additional searchable fields."""
        enriched = dict(registration_request) if registration_request else {}
        enriched.pop("documents", None)
        if registration.rental_property and registration.rental_property.jurisdiction:
            enriched["jurisdiction"] = registration.rental_property.jurisdiction
        return enriched

    @classmethod
    def _create_strata_hotel_registration(cls, registration_request: dict) -> StrataHotelRegistration:
        registration_details = (
            registration_request.get("registration") if isinstance(registration_request, dict) else registration_request
        )

        business_details_dict = registration_details.get("businessDetails")
        mailing_address = business_details_dict.get("mailingAddress")

        representatives = [
            StrataHotelRepresentative(
                contact=Contact(
                    firstname=representative.get("firstName"),
                    lastname=representative.get("lastName"),
                    middlename=representative.get("middleName"),
                    email=representative.get("emailAddress"),
                    phone_extension=representative.get("extension"),
                    fax_number=representative.get("faxNumber"),
                    phone_number=representative.get("phoneNumber"),
                    phone_country_code=representative.get("phoneCountryCode"),
                    job_title=representative.get("jobTitle"),
                )
            )
            for representative in registration_details.get("strataHotelRepresentatives")
        ]

        strata_hotel_details_dict = registration_details.get("strataHotelDetails")
        strata_hotel_location_dict = strata_hotel_details_dict.get("location")

        strata_hotel_buildings = [
            StrataHotelBuilding(
                address=Address(
                    country=building.get("country"),
                    street_address=building.get("address"),
                    street_address_additional=building.get("addressLineTwo"),
                    city=building.get("city"),
                    province=building.get("province"),
                    postal_code=building.get("postalCode"),
                    location_description=building.get("locationDescription"),
                ),
            )
            for building in strata_hotel_details_dict.get("buildings")
        ]

        strata_hotel = StrataHotel(
            legal_name=business_details_dict.get("legalName"),
            home_jurisdiction=business_details_dict.get("homeJurisdiction"),
            business_number=business_details_dict.get("businessNumber"),
            attorney_name=business_details_dict.get("legalName"),
            mailingAddress=Address(
                country=mailing_address.get("country"),
                street_address=mailing_address.get("address"),
                street_address_additional=mailing_address.get("addressLineTwo"),
                city=mailing_address.get("city"),
                province=mailing_address.get("province"),
                postal_code=mailing_address.get("postalCode"),
                location_description=mailing_address.get("locationDescription"),
            ),
            brand_name=strata_hotel_details_dict.get("brand", {}).get("name"),
            website=strata_hotel_details_dict.get("brand", {}).get("website"),
            number_of_units=strata_hotel_details_dict.get("numberOfUnits"),
            category=strata_hotel_details_dict.get("category"),
            unit_listings=strata_hotel_details_dict.get("unitListings"),
            location=Address(
                country=strata_hotel_location_dict.get("country"),
                street_address=strata_hotel_location_dict.get("address"),
                street_address_additional=strata_hotel_location_dict.get("addressLineTwo"),
                city=strata_hotel_location_dict.get("city"),
                province=strata_hotel_location_dict.get("province"),
                postal_code=strata_hotel_location_dict.get("postalCode"),
                location_description=strata_hotel_location_dict.get("locationDescription"),
            ),
            buildings=strata_hotel_buildings,
            representatives=representatives,
        )

        if attorney_details_dict := business_details_dict.get("registeredOfficeOrAttorneyForServiceDetails"):
            strata_hotel.attorney_name = attorney_details_dict.get("attorneyName")
            if attorney_mailing_address_dict := attorney_details_dict.get("mailingAddress"):
                strata_hotel.registered_office_attorney_mailing_address = Address(
                    country=attorney_mailing_address_dict.get("country"),
                    street_address=attorney_mailing_address_dict.get("address"),
                    street_address_additional=attorney_mailing_address_dict.get("addressLineTwo"),
                    city=attorney_mailing_address_dict.get("city"),
                    province=attorney_mailing_address_dict.get("province"),
                    postal_code=attorney_mailing_address_dict.get("postalCode"),
                    location_description=mailing_address.get("locationDescription"),
                )

        strata_hotel_registration = StrataHotelRegistration(strata_hotel=strata_hotel)
        return strata_hotel_registration

    @classmethod
    def _create_platform_registration(cls, registration_request: dict) -> PlatformRegistration:
        registration_details = (
            registration_request.get("registration") if isinstance(registration_request, dict) else registration_request
        )

        business_details_dict = registration_details.get("businessDetails") or {}
        platform_details = registration_details.get("platformDetails") or {}
        mailing_address = business_details_dict.get("mailingAddress") or {}

        representatives = [
            PlatformRepresentative(
                contact=Contact(
                    firstname=representative.get("firstName"),
                    lastname=representative.get("lastName"),
                    middlename=representative.get("middleName"),
                    email=representative.get("emailAddress"),
                    phone_extension=representative.get("extension"),
                    fax_number=representative.get("faxNumber"),
                    phone_number=representative.get("phoneNumber"),
                    phone_country_code=representative.get("phoneCountryCode"),
                    job_title=representative.get("jobTitle"),
                )
            )
            for representative in registration_details.get("platformRepresentatives", [])
        ]

        platform_brands = [
            PlatformBrand(name=brand.get("name"), website=brand.get("website"))
            for brand in platform_details.get("brands", [])
        ]

        platform = Platform(
            legal_name=business_details_dict.get("legalName"),
            home_jurisdiction=business_details_dict.get("homeJurisdiction"),
            business_number=business_details_dict.get("businessNumber"),
            cpbc_licence_number=business_details_dict.get("consumerProtectionBCLicenceNumber"),
            primary_non_compliance_notice_email=business_details_dict.get("noticeOfNonComplianceEmail"),
            secondary_non_compliance_notice_email=business_details_dict.get("noticeOfNonComplianceOptionalEmail"),
            primary_take_down_request_email=business_details_dict.get("takeDownRequestEmail"),
            secondary_take_down_request_email=business_details_dict.get("takeDownRequestOptionalEmail"),
            attorney_name=business_details_dict.get("legalName"),
            listing_size=platform_details.get("listingSize"),
            mailingAddress=Address(
                country=mailing_address.get("country"),
                street_address=mailing_address.get("address"),
                street_address_additional=mailing_address.get("addressLineTwo"),
                city=mailing_address.get("city"),
                province=mailing_address.get("province"),
                postal_code=mailing_address.get("postalCode"),
                location_description=mailing_address.get("locationDescription"),
            ),
            brands=platform_brands,
            representatives=representatives,
        )

        if attorney_details_dict := business_details_dict.get("registeredOfficeOrAttorneyForServiceDetails"):
            platform.attorney_name = attorney_details_dict.get("attorneyName")
            if attorney_mailing_address_dict := attorney_details_dict.get("mailingAddress"):
                platform.registered_office_attorney_mailing_address = Address(
                    country=attorney_mailing_address_dict.get("country"),
                    street_address=attorney_mailing_address_dict.get("address"),
                    street_address_additional=attorney_mailing_address_dict.get("addressLineTwo"),
                    city=attorney_mailing_address_dict.get("city"),
                    province=attorney_mailing_address_dict.get("province"),
                    postal_code=attorney_mailing_address_dict.get("postalCode"),
                    location_description=attorney_mailing_address_dict.get("locationDescription"),
                )

        platform_registration = PlatformRegistration(platform=platform)
        return platform_registration

    @classmethod
    def _create_host_registration(cls, registration_request: dict) -> RentalProperty:
        registration_request = RegistrationRequest(**registration_request).registration

        jurisdiction = None
        if registration_request.strRequirements and isinstance(registration_request.strRequirements, dict):
            jurisdiction = registration_request.strRequirements.get("organizationNm")
        if not jurisdiction and getattr(registration_request.unitDetails, "jurisdiction", None):
            jurisdiction = registration_request.unitDetails.jurisdiction

        rental_property = RentalProperty(
            address=Address(
                country=registration_request.unitAddress.country,
                street_address=registration_request.unitAddress.streetName,
                street_number=registration_request.unitAddress.streetNumber,
                unit_number=registration_request.unitAddress.unitNumber,
                street_address_additional=registration_request.unitAddress.addressLineTwo,
                city=registration_request.unitAddress.city,
                province=registration_request.unitAddress.province,
                postal_code=registration_request.unitAddress.postalCode,
            ),
            nickname=registration_request.unitAddress.nickname,
            parcel_identifier=registration_request.unitDetails.parcelIdentifier,
            local_business_licence=registration_request.unitDetails.businessLicense,
            local_business_licence_expiry_date=(
                datetime.strptime(registration_request.unitDetails.businessLicenseExpiryDate, "%Y-%m-%d").date()
                if registration_request.unitDetails.businessLicenseExpiryDate
                else None
            ),
            bl_exempt_reason=registration_request.unitDetails.blExemptReason,
            space_type=registration_request.unitDetails.rentalUnitSpaceType,
            host_residence=registration_request.unitDetails.hostResidence,
            is_unit_on_principal_residence_property=registration_request.unitDetails.isUnitOnPrincipalResidenceProperty,
            number_of_rooms_for_rent=registration_request.unitDetails.numberOfRoomsForRent,
            property_type=registration_request.unitDetails.propertyType,
            ownership_type=registration_request.unitDetails.ownershipType,
            pr_exempt_reason=registration_request.unitDetails.prExemptReason,
            property_listings=[PropertyListing(url=listing.url) for listing in registration_request.listingDetails],
            strata_hotel_registration_number=registration_request.unitDetails.strataHotelRegistrationNumber,
            strata_hotel_category=registration_request.unitDetails.strataHotelCategory,
            rental_space_option=registration_request.unitDetails.rentalUnitSetupOption,
            host_type=registration_request.unitDetails.hostType,
            jurisdiction=jurisdiction,
        )

        if property_manager_info := registration_request.propertyManager:
            property_manager = cls._create_property_manager(property_manager_info)
            rental_property.property_manager = property_manager

        primary_property_contact = PropertyContact()
        primary_property_contact.is_primary = True
        primary_property_contact.contact_type = registration_request.primaryContact.contactType
        primary_property_contact.business_legal_name = registration_request.primaryContact.businessLegalName
        primary_property_contact.contact = Contact(
            firstname=registration_request.primaryContact.firstName,
            lastname=registration_request.primaryContact.lastName,
            middlename=registration_request.primaryContact.middleName,
            email=registration_request.primaryContact.emailAddress,
            preferredname=registration_request.primaryContact.preferredName,
            phone_extension=registration_request.primaryContact.extension,
            fax_number=registration_request.primaryContact.faxNumber,
            phone_country_code=registration_request.primaryContact.phoneCountryCode,
            phone_number=registration_request.primaryContact.phoneNumber,
            date_of_birth=registration_request.primaryContact.dateOfBirth,
            social_insurance_number=registration_request.primaryContact.socialInsuranceNumber,
            business_number=registration_request.primaryContact.businessNumber,
            address=Address(
                country=registration_request.primaryContact.mailingAddress.country,
                street_address=registration_request.primaryContact.mailingAddress.address,
                street_address_additional=registration_request.primaryContact.mailingAddress.addressLineTwo,
                city=registration_request.primaryContact.mailingAddress.city,
                province=registration_request.primaryContact.mailingAddress.province,
                postal_code=registration_request.primaryContact.mailingAddress.postalCode,
            ),
        )
        rental_property.contacts.append(primary_property_contact)
        if registration_request.secondaryContact:
            secondary_property_contact = PropertyContact()
            secondary_property_contact.is_primary = False
            secondary_property_contact.contact_type = registration_request.secondaryContact.contactType
            secondary_property_contact.business_legal_name = registration_request.secondaryContact.businessLegalName
            secondary_property_contact.contact = Contact(
                firstname=registration_request.secondaryContact.firstName,
                lastname=registration_request.secondaryContact.lastName,
                middlename=registration_request.secondaryContact.middleName,
                email=registration_request.secondaryContact.emailAddress,
                preferredname=registration_request.secondaryContact.preferredName,
                phone_extension=registration_request.secondaryContact.extension,
                fax_number=registration_request.secondaryContact.faxNumber,
                phone_country_code=registration_request.secondaryContact.phoneCountryCode,
                phone_number=registration_request.secondaryContact.phoneNumber,
                date_of_birth=registration_request.secondaryContact.dateOfBirth,
                social_insurance_number=registration_request.secondaryContact.socialInsuranceNumber,
                business_number=registration_request.secondaryContact.businessNumber,
                address=(
                    Address(
                        country=registration_request.secondaryContact.mailingAddress.country,
                        street_address=registration_request.secondaryContact.mailingAddress.address,
                        street_address_additional=registration_request.secondaryContact.mailingAddress.addressLineTwo,
                        city=registration_request.secondaryContact.mailingAddress.city,
                        province=registration_request.secondaryContact.mailingAddress.province,
                        postal_code=registration_request.secondaryContact.mailingAddress.postalCode,
                    )
                    if registration_request.secondaryContact.mailingAddress
                    else None
                ),
            )
            rental_property.contacts.append(secondary_property_contact)

        return rental_property

    @classmethod
    def _create_property_manager(cls, property_manager_info):
        property_manager = PropertyManager(property_manager_type=property_manager_info.propertyManagerType)

        if property_manager_info.propertyManagerType == PropertyManager.PropertyManagerType.BUSINESS:
            property_manager.business_legal_name = (property_manager_info.business.legalName,)
            property_manager.business_number = (property_manager_info.business.businessNumber,)
            property_manager.business_mailing_address = Address(
                country=property_manager_info.business.mailingAddress.country,
                street_address=property_manager_info.business.mailingAddress.address,
                street_address_additional=property_manager_info.business.mailingAddress.addressLineTwo,
                city=property_manager_info.business.mailingAddress.city,
                province=property_manager_info.business.mailingAddress.province,
                postal_code=property_manager_info.business.mailingAddress.postalCode,
            )
            primary_contact = property_manager_info.business.primaryContact
            property_manager_primary_contact = Contact(
                firstname=primary_contact.firstName,
                lastname=primary_contact.lastName,
                middlename=primary_contact.middleName,
                preferredname=primary_contact.preferredName,
                email=primary_contact.emailAddress,
                phone_country_code=primary_contact.phoneCountryCode,
                phone_number=primary_contact.phoneNumber,
                phone_extension=primary_contact.extension,
                fax_number=primary_contact.faxNumber,
            )
            property_manager.primary_contact = property_manager_primary_contact

        elif property_manager_info.propertyManagerType == PropertyManager.PropertyManagerType.INDIVIDUAL:
            property_manager_primary_contact = Contact(
                firstname=property_manager_info.contact.firstName,
                lastname=property_manager_info.contact.lastName,
                middlename=property_manager_info.contact.middleName,
                preferredname=property_manager_info.contact.preferredName,
                email=property_manager_info.contact.emailAddress,
                phone_country_code=property_manager_info.contact.phoneCountryCode,
                phone_number=property_manager_info.contact.phoneNumber,
                phone_extension=property_manager_info.contact.extension,
                fax_number=property_manager_info.contact.faxNumber,
            )

            if property_manager_info.contact.mailingAddress:
                property_manager_primary_contact.address = Address(
                    country=property_manager_info.contact.mailingAddress.country,
                    street_address=property_manager_info.contact.mailingAddress.address,
                    street_address_additional=property_manager_info.contact.mailingAddress.addressLineTwo,
                    city=property_manager_info.contact.mailingAddress.city,
                    province=property_manager_info.contact.mailingAddress.province,
                    postal_code=property_manager_info.contact.mailingAddress.postalCode,
                )

            property_manager.primary_contact = property_manager_primary_contact
        return property_manager

    @classmethod
    def list_registrations(
        cls,
        account_id: int = None,
        status: str = None,
        registration_type: str = None,
        sort_by: str = RegistrationSortBy.ID,
        sort_desc: bool = False,
        offset: int = 1,
        limit: int = 50,
        has_email_failure: bool | None = None,
    ):
        """List registrations for current user in a paginated manner."""
        UserService.get_or_create_user_in_context()
        query = Registration.query

        if not UserService.is_strr_staff_or_system():
            query = query.filter(Registration.sbc_account_id == (int(account_id) if account_id else None))
        if status:
            query = query.filter(Registration.status == status.upper())
        if registration_type:
            query = query.filter(Registration.registration_type == registration_type.upper())
        query = Registration.apply_email_failure_filter(query, has_email_failure)

        sort_column_meta = {RegistrationSortBy.ID: Registration.id, RegistrationSortBy.STATUS: Registration.status}
        sort_column = sort_column_meta[sort_by.upper()] if sort_by else sort_column_meta[RegistrationSortBy.ID]
        query = query.order_by(sort_column.desc() if sort_desc else sort_column.asc())
        query = Registration.apply_serialization_eager_loading(query)
        paginated_result = query.paginate(per_page=limit, page=offset)
        # pylint: disable=import-outside-toplevel
        from strr_api.models.application import Application
        from strr_api.models.interactions import CustomerInteraction

        CustomerInteraction.populate_registration_email_failure_flags(
            paginated_result.items, application_model=Application, known_filter=has_email_failure
        )

        return {
            "page": offset,
            "limit": limit,
            "registrations": RegistrationService.serialize_many(paginated_result.items),
            "total": paginated_result.total,
        }

    @classmethod
    def _get_registration_number(cls, registration_details: dict):
        registration_type = registration_details.get("registrationType")

        registration_code = None
        if registration_type == RegistrationType.HOST.value:
            is_application_initiated_by_property_manager = registration_details.get("propertyManager", {}).get(
                "initiatedByPropertyManager", False
            )
            if is_application_initiated_by_property_manager:
                registration_code = "PM"
            else:
                registration_code = "H"
        elif registration_type == RegistrationType.PLATFORM.value:
            registration_code = "PL"
        elif registration_type == RegistrationType.STRATA_HOTEL.value:
            registration_code = "ST"
        while True:
            random_digits = "".join(random.choices("0123456789", k=9))
            registration_number = f"{registration_code}{random_digits}"
            if Registration.query.filter(Registration.registration_number == registration_number).one_or_none() is None:
                return registration_number

    @classmethod
    def get_registration(cls, account_id, registration_id):
        """Get registration by id for current user. Examiners are exempted from user_id check."""
        UserService.get_or_create_user_in_context()
        query = Registration.query.filter_by(id=registration_id)
        if not UserService.is_strr_staff_or_system():
            query = query.filter_by(sbc_account_id=int(account_id) if account_id else None)
        return query.one_or_none()

    @classmethod
    def get_registration_by_id(cls, registration_id):
        """Get registration by id."""
        return Registration.query.filter_by(id=registration_id).one_or_none()

    @classmethod
    def find_by_registration_number(cls, registration_number):
        """Get registration by registration number."""
        return Registration.query.filter_by(registration_number=registration_number).one_or_none()

    @classmethod
    def is_registration_valid(cls, registration_number) -> bool:
        """Returns whether a registration number is valid."""
        is_valid = False
        registration = Registration.query.filter_by(registration_number=registration_number).one_or_none()
        if registration and registration.status == RegistrationStatus.ACTIVE:
            is_valid = True
        return is_valid

    @classmethod
    def generate_registration_certificate(cls, registration: Registration):
        """Generate registration PDF certificate."""
        user = UserService.get_or_create_user_in_context()
        issued_date = datetime.now(timezone.utc)
        primary_property_contact = list(filter(lambda x: x.is_primary is True, registration.rental_property.contacts))[
            0
        ]
        data = {
            "registration_number": f"{registration.registration_number}",
            "creation_date": f'{registration.start_date.strftime("%B %d, %Y")}',
            "expiry_date": f'{registration.expiry_date.strftime("%B %d, %Y")}',
            "issued_date": f'{issued_date.strftime("%B %d, %Y")}',
            "rental_address": registration.rental_property.address.to_oneline_address(),
            "rental_type": registration.rental_property.property_type.value,
            "registrant": primary_property_contact.contact.full_name(),
            "host": primary_property_contact.contact.full_name(),
        }
        rendered_template = render_template("certificate.html", **data)
        pdf_binary = HTML(string=rendered_template).render().write_pdf()

        certificate = Certificate(
            registration_id=registration.id,
            issued_date=issued_date,
            issuer_id=user.id if user else None,
            certificate=pdf_binary,
        )

        certificate.save()

        EventsService.save_event(
            event_type=Events.EventType.REGISTRATION,
            event_name=Events.EventName.CERTIFICATE_ISSUED,
            registration_id=registration.id,
            visible_to_applicant=True,
        )
        return certificate

    @classmethod
    def get_latest_certificate(cls, registration: Registration):
        """Get latest PDF certificate for a given registration."""
        query = Certificate.query.filter(Certificate.registration_id == registration.id)
        return query.order_by(Certificate.issued_date.desc()).limit(1).one_or_none()

    @classmethod
    def serialize(cls, registration: Registration, applications: list | None = None) -> dict:
        """Returns registration JSON."""
        return RegistrationSerializer.serialize(registration=registration, applications=applications)

    @classmethod
    def serialize_many(cls, registrations: list[Registration]) -> list[dict]:
        """Serialize a page of registrations using a single batched applications query (no N+1)."""
        # pylint: disable=import-outside-toplevel
        from sqlalchemy.orm import joinedload

        from strr_api.models.application import Application

        if not registrations:
            return []

        batch_apps_start = perf_counter()
        apps_by_reg_id: dict[int, list[Application]] = {}
        prefetched_apps = (
            Application.query.filter(Application.registration_id.in_([reg.id for reg in registrations]))
            .options(joinedload(Application.reviewer), joinedload(Application.decider))
            .all()
        )
        for application in prefetched_apps:
            apps_by_reg_id.setdefault(application.registration_id, []).append(application)
        batch_apps_ms = (perf_counter() - batch_apps_start) * 1000

        serialize_start = perf_counter()
        results = [cls.serialize(reg, applications=apps_by_reg_id.get(reg.id, [])) for reg in registrations]
        logger.info(
            "RegistrationService.serialize_many batch_apps=%.2fms serialize=%.2fms count=%d",
            batch_apps_ms,
            (perf_counter() - serialize_start) * 1000,
            len(results),
        )
        return results

    @classmethod
    def enrich_document_added_on_from_gcp(cls, registration_dict: dict) -> None:
        """Overwrite addedOn for each document with the GCP blob creation timestamp."""
        file_keys = [doc.get("fileKey") for doc in registration_dict.get("documents", []) if doc.get("fileKey")]
        timestamps = GCPStorageService.get_batch_registration_document_creation_times(file_keys)
        cls._apply_document_timestamps(registration_dict, timestamps)

    @staticmethod
    def _apply_document_timestamps(registration_dict: dict, timestamps: dict) -> None:
        """Overwrite addedOn for each document with the GCP blob creation timestamp."""
        for doc_item in registration_dict.get("documents", []):
            file_key = doc_item.get("fileKey")
            if file_key:
                created_iso = timestamps.get(file_key)
                if created_iso:
                    doc_item["addedOn"] = created_iso

    @classmethod
    def update_registration_status(
        cls, registration: Registration, json_input: dict, reviewer: User = None
    ) -> Registration:
        """Updates the registration status."""
        status = json_input.get("status")
        email_content = json_input.get("emailContent")
        previous_status = registration.status
        event_status_map = {
            "EXPIRED": Events.EventName.REGISTRATION_EXPIRED,
            "SUSPENDED": Events.EventName.NON_COMPLIANCE_SUSPENDED,
            "CANCELLED": Events.EventName.REGISTRATION_CANCELLED,
        }
        event_name = None
        if status == RegistrationStatus.ACTIVE.value:
            # Always fire an approval event when setting ACTIVE, regardless of previous status.
            # This ensures Update Approval on an already ACTIVE renewal registration always
            # writes a history entry and triggers the approval email.
            if previous_status == RegistrationStatus.SUSPENDED:
                event_name = Events.EventName.REGISTRATION_REINSTATED
            else:
                event_name = Events.EventName.REGISTRATION_APPROVED
        elif status != previous_status.value or registration.is_set_aside:
            event_name = event_status_map.get(status)

        registration.status = status
        registration.is_set_aside = False
        registration.noc_status = None
        if status == RegistrationStatus.CANCELLED.value:
            registration.cancelled_date = datetime.now(timezone.utc)
        registration.decider_id = reviewer.id
        registration.save()

        reviewer_id = reviewer.id if reviewer else None
        if status == RegistrationStatus.ACTIVE.value:
            RegistrationService.update_conditions_of_registration(registration, json_input, reviewer_id)

        if event_name:
            EventsService.save_event(
                event_type=Events.EventType.REGISTRATION,
                event_name=event_name,
                registration_id=registration.id,
                user_id=reviewer_id,
                visible_to_applicant=True,
            )
        EmailService.send_registration_status_update_email(registration, email_content)
        return registration

    @staticmethod
    def update_conditions_of_registration(registration: Registration, json_input: dict, reviewer_id=None) -> None:
        """Create, update or delete a registration's conditions of approval from `json_input`, and record an event."""
        registration_conditions = registration.conditionsOfApproval
        if conditions_of_approval := json_input.get("conditionsOfApproval"):
            pre_defined_conditions = conditions_of_approval.get("predefinedConditions")
            custom_conditions = conditions_of_approval.get("customConditions")
            min_booking_days = conditions_of_approval.get("minBookingDays")
            if pre_defined_conditions or custom_conditions or min_booking_days is not None:
                if not registration_conditions:
                    registration_conditions = ConditionsOfApproval()
                    registration.conditionsOfApproval = registration_conditions
                registration_conditions.preapproved_conditions = pre_defined_conditions
                registration_conditions.custom_conditions = custom_conditions
                registration_conditions.minBookingDays = min_booking_days
                registration_conditions.save()
                EventsService.save_event(
                    event_type=Events.EventType.REGISTRATION,
                    event_name=Events.EventName.CONDITIONS_OF_APPROVAL_UPDATED,
                    registration_id=registration.id,
                    user_id=reviewer_id,
                    visible_to_applicant=True,
                    details=json_input.get("emailContent"),
                )
            else:
                if registration_conditions:
                    registration_conditions.delete()
                    EventsService.save_event(
                        event_type=Events.EventType.REGISTRATION,
                        event_name=Events.EventName.CONDITIONS_OF_APPROVAL_UPDATED,
                        registration_id=registration.id,
                        user_id=reviewer_id,
                        visible_to_applicant=True,
                        details=None,
                    )
        else:
            if registration_conditions:
                registration_conditions.delete()
                EventsService.save_event(
                    event_type=Events.EventType.REGISTRATION,
                    event_name=Events.EventName.CONDITIONS_OF_APPROVAL_UPDATED,
                    registration_id=registration.id,
                    user_id=reviewer_id,
                    visible_to_applicant=True,
                    details=None,
                )

    @staticmethod
    def find_all_by_host_sin(sin: str, count_only=False) -> list[Registration] | int:
        """Return all registrations with the given host SIN."""
        query = (
            Registration.query.join(RentalProperty, Registration.id == RentalProperty.registration_id)
            .join(PropertyContact, RentalProperty.id == PropertyContact.property_id)
            .join(Contact, PropertyContact.contact_id == Contact.id)
            .filter(Registration.status.in_([RegistrationStatus.ACTIVE, RegistrationStatus.SUSPENDED]))
            .filter(PropertyContact.is_primary)
            .filter(PropertyContact.contact_type == PropertyContact.ContactType.INDIVIDUAL)
            .filter(Contact.social_insurance_number == sin)
        )
        if count_only:
            return query.count()
        return query.all()

    @staticmethod
    def update_host_unit_address(registration: Registration, unit_address: dict, user: User) -> Registration:
        """Updates the rental unit address for a registration."""
        if not registration.rental_property or not registration.rental_property.address:
            raise ValueError("Rental property or address not found for registration.")

        address_obj = registration.rental_property.address
        previous_address_details = (
            f"Previous Address: Street Number={address_obj.street_number} "
            f"Street Name={address_obj.street_address}, "
            f"Street Additional={address_obj.street_address_additional}, "
            f"City={address_obj.city}, Province={address_obj.province}, "
            f"Postal Code={address_obj.postal_code}"
        )

        key_map = {
            "streetName": "street_address",
            "addressLineTwo": "street_address_additional",
            "postalCode": "postal_code",
            "unitNumber": "unit_number",
            "streetNumber": "street_number",
            "city": "city",
            "province": "province",
            "locationDescription": "location_description",
            "jurisdiction": "jurisdiction",
        }

        update_applied = False
        jurisdiction_provided = False

        for key, value in unit_address.items():
            model_key = key_map.get(key)
            if key == "jurisdiction":
                if registration.rental_property.jurisdiction != value:
                    registration.rental_property.jurisdiction = value
                    jurisdiction_provided = True
                    update_applied = True
            elif model_key and hasattr(address_obj, model_key):
                current_value = getattr(address_obj, model_key)
                if current_value != value:
                    setattr(address_obj, model_key, value)
                    update_applied = True

        if update_applied:
            jurisdiction_update_warning = None
            if not jurisdiction_provided:
                try:
                    RegistrationService._update_jurisdiction_for_address(registration)
                except JurisdictionUpdateException as exception:
                    jurisdiction_update_warning = exception.message
                    logger.warning(
                        "Address updated for registration %s but jurisdiction lookup failed: %s",
                        registration.id,
                        exception.message,
                    )
            RegistrationService._sync_unit_address_to_registration_json(registration)
            registration.updated_date = utcnow_naive()
            db.session.add(address_obj)
            db.session.add(registration.rental_property)
            registration.save()
            event_details = previous_address_details
            if jurisdiction_update_warning:
                event_details = (
                    f"{previous_address_details}; Jurisdiction lookup warning: {jurisdiction_update_warning}"
                )
            EventsService.save_event(
                event_type=Events.EventType.REGISTRATION,
                event_name=Events.EventName.HOST_REGISTRATION_UNIT_ADDRESS_UPDATED,
                registration_id=registration.id,
                details=event_details,
                user_id=user.id,
                visible_to_applicant=True,
            )
        return registration

    @staticmethod
    def _sync_unit_address_to_registration_json(registration: Registration) -> None:
        """Keep registration_json (and thus registration_tsv) in sync after unit address/jurisdiction updates."""
        if not isinstance(registration.registration_json, dict) or not registration.rental_property:
            return

        reg_json = deepcopy(registration.registration_json)
        unit_addr = RegistrationSerializer._serialize_unit_address(  # pylint: disable=protected-access
            registration.rental_property
        )
        existing_addr = reg_json.get("unitAddress") if isinstance(reg_json.get("unitAddress"), dict) else {}
        reg_json["unitAddress"] = {**existing_addr, **unit_addr}

        jurisdiction = registration.rental_property.jurisdiction
        if jurisdiction:
            reg_json["jurisdiction"] = jurisdiction
            if isinstance(reg_json.get("unitDetails"), dict):
                reg_json["unitDetails"]["jurisdiction"] = jurisdiction

        registration.registration_json = reg_json
        flag_modified(registration, "registration_json")

    PRIMARY_CONTACT_EMAIL_PATH = "primaryContact.emailAddress"
    SECONDARY_CONTACT_EMAIL_PATH = "secondaryContact.emailAddress"
    CONTACT_EMAIL_FIELD_PATHS = (
        PRIMARY_CONTACT_EMAIL_PATH,
        SECONDARY_CONTACT_EMAIL_PATH,
        "propertyManager.contact.emailAddress",
        "propertyManager.business.primaryContact.emailAddress",
    )

    @staticmethod
    def _get_nested_dict_value(data: dict, path: str):
        """Get a nested dictionary value using dot notation."""
        if not data:
            return None
        value = data
        for key in path.split("."):
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return None
        return value

    @staticmethod
    def _set_nested_dict_value(data: dict, path: str, new_value):
        """Set a nested dictionary value using dot notation, creating intermediate dicts as needed."""
        keys = path.split(".")
        curr = data
        for key in keys[:-1]:
            if key not in curr or not isinstance(curr[key], dict):
                curr[key] = {}
            curr = curr[key]
        curr[keys[-1]] = new_value

    @staticmethod
    def _resolve_contact_for_email_path(registration: Registration, field_path: str) -> Contact | None:
        """Resolve the underlying Contact DB record corresponding to a registration email path."""
        rental_property = registration.rental_property
        if not rental_property:
            return None

        if field_path in (
            RegistrationService.PRIMARY_CONTACT_EMAIL_PATH,
            RegistrationService.SECONDARY_CONTACT_EMAIL_PATH,
        ):
            is_primary = field_path == RegistrationService.PRIMARY_CONTACT_EMAIL_PATH
            return next(
                (pc.contact for pc in rental_property.contacts if pc.is_primary is is_primary and pc.contact),
                None,
            )

        if field_path in (
            "propertyManager.contact.emailAddress",
            "propertyManager.business.primaryContact.emailAddress",
        ):
            return rental_property.property_manager.primary_contact if rental_property.property_manager else None

        return None

    @staticmethod
    def _sync_contact_email_to_db(registration: Registration, field_path: str, new_email: str):
        """Sync updated email address to the underlying Contact DB record when present."""
        if contact := RegistrationService._resolve_contact_for_email_path(registration, field_path):
            contact.email = new_email

    @staticmethod
    def update_registration(registration: Registration, update_data: dict, user: User) -> Registration:
        """
        Updates registration details and creates an event with change tracking.

        Supports updating primaryContact.emailAddress, secondaryContact.emailAddress,
        propertyManager.contact.emailAddress, and propertyManager.business.primaryContact.emailAddress.
        """
        registration_json = deepcopy(registration.registration_json) if registration.registration_json else {}

        # Use serializer as source of truth for current values because registration_json can be partial overrides.
        serialized_reg = None
        try:
            serialized_reg = RegistrationSerializer.serialize(registration)
        except Exception:
            serialized_reg = None

        source_data = serialized_reg if serialized_reg is not None else registration_json
        changes = []
        for field_path in RegistrationService.CONTACT_EMAIL_FIELD_PATHS:
            new_email = RegistrationService._get_nested_dict_value(update_data, field_path)
            if new_email is None:
                continue

            real_old_value = RegistrationService._get_nested_dict_value(source_data, field_path)
            if real_old_value == new_email:
                continue

            RegistrationService._set_nested_dict_value(registration_json, field_path, new_email)
            RegistrationService._sync_contact_email_to_db(registration, field_path, new_email)
            changes.append(
                {
                    "field": field_path,
                    "oldValue": real_old_value,
                    "newValue": new_email,
                }
            )

        if not changes:
            return registration

        registration.registration_json = registration_json
        registration.updated_date = utcnow_naive()
        flag_modified(registration, "registration_json")
        registration.save()

        event_details = json.dumps({"changes": changes})

        EventsService.save_event(
            event_type=Events.EventType.REGISTRATION,
            event_name=Events.EventName.REGISTRATION_UPDATED,
            registration_id=registration.id,
            details=event_details,
            user_id=user.id,
            visible_to_applicant=True,
        )

        return registration

    @staticmethod
    def _update_jurisdiction_for_address(registration: Registration):
        """Update the jurisdiction for a registration based on its current address."""
        try:
            from strr_api.services.approval_service import ApprovalService  # pylint: disable=import-outside-toplevel

            address_obj = registration.rental_property.address
            address_line_1 = ""
            if address_obj.unit_number:
                address_line_1 = f"{address_obj.unit_number}-"
            address_line_1 = f"{address_line_1}{address_obj.street_number} {address_obj.street_address}"
            address = f"{address_line_1}, {address_obj.city}, {address_obj.province}"

            organization = ApprovalService.getSTRDataForAddress(address)
            if (
                organization
                and organization.get("organizationNm") is not None
                and organization.get("organizationNm").strip()
            ):
                new_jurisdiction = organization.get("organizationNm")
                registration.rental_property.jurisdiction = new_jurisdiction
            else:
                raise JurisdictionUpdateException(
                    message=f"No jurisdiction found for address: {address}. Manual jurisdiction selection required."
                )
        except Exception as e:
            if isinstance(e, JurisdictionUpdateException):
                raise
            logger.error(traceback.format_exc())
            raise JurisdictionUpdateException(
                message=f"Error updating jurisdiction for registration {registration.id}: {e}"
            ) from e

    @staticmethod
    def create_registration_for_permit_validation(registration, user_id):
        """Creates registration with minimum details for permit validation"""
        registration_obj = Registration(
            sbc_account_id=registration.get("sbc_account_id"),
            status=registration.get("status"),
            registration_number=registration.get("registration_number"),
            start_date=registration.get("start_date"),
            expiry_date=registration.get("expiry_date"),
            registration_type=registration.get("registration_type"),
            user_id=user_id,
        )
        registration_obj.rental_property = RentalProperty(
            address=Address(
                country=registration.get("country"),
                street_address=registration.get("street_address"),
                street_number=registration.get("street_number"),
                unit_number=registration.get("unit_number"),
                street_address_additional=registration.get("street_address_additional"),
                city=registration.get("city"),
                province=registration.get("province"),
                postal_code=registration.get("postalcode"),
            ),
            nickname=registration.get("nickname"),
            parcel_identifier=registration.get("parcel_identifier"),
            space_type=registration.get("space_type"),
            host_residence=registration.get("host_residence"),
            is_unit_on_principal_residence_property=registration.get("is_unit_on_principal_residence_property"),
            number_of_rooms_for_rent=registration.get("number_of_rooms_for_rent"),
            property_type=registration.get("property_type"),
            ownership_type=registration.get("ownership_type"),
            pr_exempt_reason=registration.get("pr_exempt_reason"),
        )
        registration_obj.save()

    @staticmethod
    def update_registration_dates(registration: Registration, expiry_date: str) -> Registration:
        """Updates start date, expiry date and status based on the expiry date string."""
        expiry_date = datetime.strptime(expiry_date, "%Y-%m-%d")
        registration.expiry_date = datetime.combine(expiry_date.date(), time(23, 59, 59))
        start_date = expiry_date - relativedelta(years=1)
        registration.start_date = datetime.combine(start_date.date(), time(8, 0, 0))
        if registration.expiry_date < datetime.now():
            registration.status = RegistrationStatus.EXPIRED
        else:
            registration.status = RegistrationStatus.ACTIVE
        registration.save()
        return registration

    @staticmethod
    def set_aside_decision(registration: Registration, user: User) -> Registration:
        """Sets aside the decision for a registration."""
        registration.is_set_aside = True
        registration.save()

        EventsService.save_event(
            event_type=Events.EventType.REGISTRATION,
            event_name=Events.EventName.REGISTRATION_DECISION_SET_ASIDE,
            details="Registration decision set aside",
            registration_id=registration.id,
            user_id=user.id,
            visible_to_applicant=True,
        )
        return registration

    @staticmethod
    def upload_document_to_registration(
        registration: Registration, file_name: str, file_type: str, file_key: str, document_type: str, user: User
    ) -> Registration:
        """Upload a document to a registration and create a database record."""
        registration_documents = registration.documents

        document = Document()
        document.file_name = file_name
        document.file_type = file_type
        document.path = file_key
        document.document_type = document_type
        document.registration_id = registration.id
        document.added_on = datetime.now(timezone.utc)

        registration_documents.append(document)
        registration.documents = registration_documents
        registration.save()

        EventsService.save_event(
            event_type=Events.EventType.REGISTRATION,
            event_name=Events.EventName.REGISTRATION_DOCUMENT_UPLOADED,
            registration_id=registration.id,
            details=f"Document uploaded: {file_name}",
            visible_to_applicant=True,
            user_id=user.id,
        )

        return registration

    @staticmethod
    def send_notice_of_consideration(registration: Registration, content: str, reviewer: User = None) -> Registration:
        """Sends the notice of consideration for a registration."""
        registration.noc_status = RegistrationNocStatus.NOC_PENDING
        notice_of_consideration = RegistrationNoticeOfConsideration()
        notice_of_consideration.content = content
        notice_of_consideration.registration_id = registration.id
        notice_of_consideration.start_date = datetime.combine(
            DateUtil.now_as_legislation_timezone() + timedelta(days=1), time(0, 1, 0)
        )
        days = current_app.config.get("NOC_EXPIRY_DAYS", 8)
        notice_of_consideration.end_date = notice_of_consideration.start_date + timedelta(days=int(days))
        notice_of_consideration.save()

        reviewer_id = reviewer.id if reviewer else None
        EventsService.save_event(
            event_type=Events.EventType.REGISTRATION,
            event_name=Events.EventName.NOC_SENT,
            registration_id=registration.id,
            user_id=reviewer_id,
        )
        EmailService.send_notice_of_consideration_for_registration(registration)
        return registration

    @staticmethod
    def assign_registration(registration: Registration, assignee_id: int) -> Registration:
        """Updates the assignee of a registration."""
        registration.reviewer_id = assignee_id
        registration.save()

        EventsService.save_event(
            event_type=Events.EventType.REGISTRATION,
            event_name=Events.EventName.REGISTRATION_ASSIGNEE_ASSIGNED,
            registration_id=registration.id,
            user_id=assignee_id,
        )

        return registration

    @staticmethod
    def unassign_registration(registration: Registration, user_id: int) -> Registration:
        """Unassigns the assignee from a registration."""
        registration.reviewer_id = None
        registration.save()

        EventsService.save_event(
            event_type=Events.EventType.REGISTRATION,
            event_name=Events.EventName.REGISTRATION_ASSIGNEE_UNASSIGNED,
            registration_id=registration.id,
            user_id=user_id,
        )

        return registration

    @staticmethod
    def search_registrations(filter_criteria: RegistrationSearch) -> dict:
        """List all registrations matching the search criteria."""
        # pylint: disable=import-outside-toplevel
        from strr_api.models.application import Application
        from strr_api.models.interactions import CustomerInteraction

        total_start = perf_counter()
        paginated_result = Registration.search_registrations(filter_criteria)

        CustomerInteraction.populate_registration_email_failure_flags(
            paginated_result.items,
            application_model=Application,
            known_filter=filter_criteria.has_email_failure,
        )
        search_results = RegistrationService.serialize_many(paginated_result.items)
        logger.info(
            "RegistrationService.search_registrations total=%.2fms count=%d total_records=%d",
            (perf_counter() - total_start) * 1000,
            len(search_results),
            paginated_result.total,
        )

        return {
            "page": filter_criteria.page,
            "limit": filter_criteria.limit,
            "registrations": search_results,
            "total": paginated_result.total,
        }

    @classmethod
    def execute_query(
        cls,
        payload: dict[str, Any],
        can_export: bool = False,
        can_read_pii: bool = False,
        can_read: bool = True,
    ) -> dict[str, Any]:
        """Execute registration query request."""
        registration_numbers = payload.get("registrationNumbers")
        updated_since_raw = payload.get("updatedSince")
        cursor_raw = payload.get("cursor")
        limit = payload.get("limit") if payload.get("limit") is not None else DEFAULT_PAGE_LIMIT

        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > MAX_PAGE_LIMIT:
            raise ValidationException(f"Page limit must be an integer between 1 and {MAX_PAGE_LIMIT}.")

        updated_since = cls.parse_timestamp(updated_since_raw) if updated_since_raw is not None else None
        scope_hash = cls.compute_scope_hash(updated_since, registration_numbers)
        cursor_position = cls.decode_and_validate_cursor(cursor_raw, scope_hash) if cursor_raw is not None else None

        if registration_numbers is not None:
            if not can_read:
                raise ValidationException(
                    f"Targeted registration lookup requires '{OAuthScope.REGISTRATIONS_READ.value}' capability."
                )
            return cls._execute_targeted_lookup(
                numbers=registration_numbers,
                cursor=cursor_position,
                limit=limit,
                scope_hash=scope_hash,
                include_pii=can_read_pii,
            )

        if not can_export:
            raise ValidationException(
                f"Full synchronization feed requires '{OAuthScope.REGISTRATIONS_EXPORT.value}' capability. "
                "Provide 'registrationNumbers' for targeted lookup."
            )

        return cls._execute_cdc_query(
            updated_since=updated_since,
            cursor_position=cursor_position,
            limit=limit,
            scope_hash=scope_hash,
            include_pii=can_read_pii,
        )

    @classmethod
    def _validate_and_partition_reg_numbers(cls, numbers: list[str]) -> tuple[list[str], list[dict[str, str]]]:
        """Deduplicate and validate registration numbers into valid list and invalid errors."""
        seen: set[str] = set()
        valid_nums: list[str] = []
        errors: list[dict[str, str]] = []

        for n in numbers:
            if not isinstance(n, str):
                continue
            cleaned = n.strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            if REG_NUM_REGEX.match(cleaned):
                valid_nums.append(cleaned)
            else:
                errors.append({"registrationNumber": cleaned, "code": "INVALID_REGISTRATION_NUMBER"})

        return valid_nums, errors

    @staticmethod
    def _ensure_active_connection_repeatable_read(sess, bind: Connection) -> None:
        """Assert an active Connection transaction is already repeatable-read before flushing pending ORM state."""
        iso_level = bind.execute(text("SHOW transaction_isolation")).scalar()
        if not isinstance(iso_level, str) or iso_level.lower() not in {"repeatable read", "serializable"}:
            raise RuntimeError(
                f"Cannot establish REPEATABLE READ snapshot on active {iso_level!r} Connection transaction."
            )
        if sess.in_transaction() and (sess.new or sess.dirty or sess.deleted):
            sess.flush()

    @classmethod
    @contextmanager
    def _repeatable_read_snapshot(cls):
        """Yield a Session running under a PostgreSQL REPEATABLE READ READ ONLY snapshot."""
        sess = db.session() if callable(db.session) else db.session
        bind = sess.get_bind()
        if bind is None or bind.dialect.name != "postgresql":
            yield sess
            return

        if isinstance(bind, Connection) and bind.in_transaction():
            cls._ensure_active_connection_repeatable_read(sess, bind)
            with Session(bind=bind, join_transaction_mode="create_savepoint") as snapshot_sess:
                yield snapshot_sess
            return

        # Always check out a fresh pooled connection from the Engine so idle caller Connections
        # (e.g. AUTOCOMMIT or psycopg2 connections) are never mutated in-place and pool_pre_ping=True stays safe.
        engine = bind.engine if isinstance(bind, Connection) else bind
        snapshot_opts = {"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
        with (
            engine.connect() as raw_conn,
            Session(bind=raw_conn.execution_options(**snapshot_opts)) as snapshot_sess,
        ):
            try:
                yield snapshot_sess
            finally:
                snapshot_sess.rollback()

    @staticmethod
    def _parse_targeted_offset(cursor: Optional[dict[str, Any]]) -> int:
        """Validate and extract non-negative integer page offset from targeted lookup cursor."""
        if cursor is None:
            return 0
        offset = cursor.get("offset")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValidationException(INVALID_CURSOR_POSITION_MSG)
        return offset

    @classmethod
    def _fetch_targeted_page(
        cls,
        page_nums: list[str],
        include_pii: bool,
        errors: list[dict[str, str]],
    ) -> list[dict[str, Any]]:
        """Load registrations, effective watermarks, and NOT_FOUND errors under one repeatable-read snapshot."""
        items: list[dict[str, Any]] = []
        with cls._repeatable_read_snapshot() as snap_sess:
            reg_rows = snap_sess.execute(
                select(Registration.id, Registration.registration_number).where(
                    Registration.registration_number.in_(page_nums)
                )
            ).all()
            reg_ids = [r[0] for r in reg_rows]
            effective_dates = cls._get_effective_updated_dates(reg_ids, session=snap_sess)
            regs = (
                cls._build_eager_loaded_query(session=snap_sess).filter(Registration.id.in_(reg_ids)).all()
                if reg_ids
                else []
            )
            reg_map = {r.registration_number: r for r in regs}

            for n in page_nums:
                if n in reg_map:
                    reg = reg_map[n]
                    items.append(
                        RegistrationSerializer.serialize_for_query(
                            reg,
                            include_pii=include_pii,
                            effective_updated_date=effective_dates.get(reg.id),
                        )
                    )
                else:
                    errors.append({"registrationNumber": n, "code": "NOT_FOUND"})
        return items

    @classmethod
    def _execute_targeted_lookup(
        cls,
        numbers: list[str],
        cursor: Optional[dict[str, Any]],
        limit: int,
        scope_hash: str,
        include_pii: bool,
    ) -> dict[str, Any]:
        """Execute targeted lookup for specific registration numbers."""
        if not numbers:
            return {"items": [], "errors": [], "nextCursor": None}
        if len(numbers) > MAX_PAGE_LIMIT:
            raise ValidationException(f"Maximum allowed registrationNumbers per request is {MAX_PAGE_LIMIT}.")

        valid_nums, errors = cls._validate_and_partition_reg_numbers(numbers)
        offset = cls._parse_targeted_offset(cursor)
        page_nums = valid_nums[offset : offset + limit]
        items = cls._fetch_targeted_page(page_nums, include_pii, errors) if page_nums else []

        next_cursor = (
            cls.generate_cursor({"offset": offset + limit}, scope_hash) if offset + limit < len(valid_nums) else None
        )
        res: dict[str, Any] = {"items": items, "nextCursor": next_cursor}
        if errors:
            res["errors"] = errors
        return res

    @staticmethod
    def _to_naive_utc(dt: datetime) -> datetime:
        """Convert an aware datetime to naive UTC matching Registration.updated_date and *_history.changed."""
        if dt.tzinfo is None:
            return dt
        return dt.astimezone(timezone.utc).replace(tzinfo=None)

    @classmethod
    def _parse_cdc_cursor(cls, cursor_position: Optional[dict[str, Any]]) -> tuple[Optional[datetime], Optional[int]]:
        """Extract (changed_timestamp_naive_utc, registration_id) from a decoded CDC cursor payload."""
        if not cursor_position:
            return None, None
        c_str = cursor_position.get("changed")
        c_reg_id = cursor_position.get("registrationId")
        if not isinstance(c_str, str) or not c_str or not isinstance(c_reg_id, int) or isinstance(c_reg_id, bool):
            raise ValidationException(INVALID_CURSOR_POSITION_MSG)
        return cls._to_naive_utc(cls.parse_timestamp(c_str)), c_reg_id

    @classmethod
    def _get_effective_updated_dates(cls, reg_ids: list[int], session: Optional[Session] = None) -> dict[int, datetime]:
        """Return the latest CDC change timestamp per registration ID across registrations and history tables."""
        if not reg_ids:
            return {}
        union_sub = cls._build_cdc_changes_subquery(reg_ids=reg_ids)
        target_session = session if session is not None else db.session
        rows = target_session.execute(
            select(union_sub.c.registration_id, func.max(union_sub.c.changed)).group_by(union_sub.c.registration_id)
        ).fetchall()
        return {r[0]: r[1] for r in rows if r[1] is not None}

    @classmethod
    def _execute_cdc_query(
        cls,
        updated_since: Optional[datetime],
        cursor_position: Optional[dict[str, Any]],
        limit: int,
        scope_hash: str,
        include_pii: bool,
    ) -> dict[str, Any]:
        """Execute CDC synchronization query ordered by (changed ASC, registration_id ASC)."""
        cursor_changed, cursor_reg_id = cls._parse_cdc_cursor(cursor_position)
        updated_since_naive = cls._to_naive_utc(updated_since) if updated_since is not None else None
        min_changed = (
            cursor_changed if (cursor_changed is not None and cursor_reg_id is not None) else updated_since_naive
        )
        union_sub = cls._build_cdc_changes_subquery(min_changed=min_changed)
        agg_sub = (
            select(union_sub.c.registration_id, func.max(union_sub.c.changed).label("max_changed"))
            .group_by(union_sub.c.registration_id)
            .subquery("agg_changes")
        )

        query = select(agg_sub.c.registration_id, agg_sub.c.max_changed).join(
            Registration, Registration.id == agg_sub.c.registration_id
        )
        if cursor_changed is not None and cursor_reg_id is not None:
            query = query.filter(
                or_(
                    agg_sub.c.max_changed > cursor_changed,
                    and_(agg_sub.c.max_changed == cursor_changed, agg_sub.c.registration_id > cursor_reg_id),
                )
            )
        elif updated_since_naive is not None:
            query = query.filter(agg_sub.c.max_changed >= updated_since_naive)

        with cls._repeatable_read_snapshot() as snap_sess:
            results = snap_sess.execute(
                query.order_by(agg_sub.c.max_changed.asc(), agg_sub.c.registration_id.asc()).limit(limit + 1)
            ).fetchall()

            has_more = len(results) > limit
            page = results[:limit]
            reg_ids = [r[0] for r in page]
            changed_map = {r[0]: r[1] for r in page}

            items = []
            if reg_ids:
                models = cls._build_eager_loaded_query(session=snap_sess).filter(Registration.id.in_(reg_ids)).all()
                m_map = {m.id: m for m in models}
                items = [
                    RegistrationSerializer.serialize_for_query(
                        m_map[r_id],
                        include_pii=include_pii,
                        effective_updated_date=changed_map.get(r_id),
                    )
                    for r_id in reg_ids
                    if r_id in m_map
                ]

            next_cursor = None
            if has_more and page:
                last_id, last_dt = page[-1][0], page[-1][1]
                iso = RegistrationSerializer.to_iso_z(last_dt) if isinstance(last_dt, datetime) else str(last_dt)
                next_cursor = cls.generate_cursor({"changed": iso, "registrationId": last_id}, scope_hash)

            return {"items": items, "nextCursor": next_cursor}

    @staticmethod
    def _build_linked_history_stmt(
        history_table,
        mapping_model,
        fk_col,
        min_changed_naive: Optional[datetime],
        reg_ids: Optional[list[int]],
    ):
        """Build a CDC subquery branch joining an entity history table via its registration mapping table."""
        filters = [mapping_model.registration_id.isnot(None), history_table.c.changed.isnot(None)]
        if reg_ids is not None:
            filters.append(mapping_model.registration_id.in_(reg_ids))
        if min_changed_naive is not None:
            filters.append(history_table.c.changed >= min_changed_naive)
        return (
            select(
                mapping_model.registration_id.label("registration_id"),
                history_table.c.changed.label("changed"),
            )
            .join(history_table, fk_col == history_table.c.id)
            .filter(*filters)
        )

    @classmethod
    def _build_cdc_changes_subquery(
        cls,
        min_changed: Optional[datetime] = None,
        reg_ids: Optional[list[int]] = None,
    ):
        """Construct unified changes subquery from registrations and historical tables."""
        min_changed_naive = cls._to_naive_utc(min_changed) if min_changed is not None else None
        reg_stmt = select(Registration.id.label("registration_id"), Registration.updated_date.label("changed"))
        if reg_ids is not None:
            reg_stmt = reg_stmt.where(Registration.id.in_(reg_ids))
        if min_changed_naive is not None:
            reg_stmt = reg_stmt.where(Registration.updated_date >= min_changed_naive)
        subqueries = [reg_stmt]
        meta = db.metadata.tables
        history_tables = (
            ("registrations_history", "id"),
            ("rental_properties_history", "registration_id"),
            ("platform_registration_history", "registration_id"),
            ("strata_hotel_registration_history", "registration_id"),
        )
        for tbl_name, col_name in history_tables:
            if tbl_name in meta:
                t = meta[tbl_name]
                col = getattr(t.c, col_name)
                filters = [col.isnot(None), t.c.changed.isnot(None)]
                if reg_ids is not None:
                    filters.append(col.in_(reg_ids))
                if min_changed_naive is not None:
                    filters.append(t.c.changed >= min_changed_naive)
                subqueries.append(select(col.label("registration_id"), t.c.changed.label("changed")).filter(*filters))
        linked_history_tables = (
            ("platforms_history", PlatformRegistration, PlatformRegistration.platform_id),
            ("strata_hotels_history", StrataHotelRegistration, StrataHotelRegistration.strata_hotel_id),
        )
        for tbl_name, mapping_model, fk_col in linked_history_tables:
            if tbl_name in meta:
                subqueries.append(
                    cls._build_linked_history_stmt(meta[tbl_name], mapping_model, fk_col, min_changed_naive, reg_ids)
                )
        return union_all(*subqueries).subquery("changes")

    @classmethod
    def _build_eager_loaded_query(cls, session: Optional[Session] = None):
        """Build Registration query with optimized eager loading to avoid N+1 queries."""
        rp = selectinload(Registration.rental_property)
        pm = rp.selectinload(RentalProperty.property_manager)
        plat = selectinload(Registration.platform_registration).selectinload(PlatformRegistration.platform)
        sh = selectinload(Registration.strata_hotel_registration).selectinload(StrataHotelRegistration.strata_hotel)

        base_query = session.query(Registration) if session is not None else Registration.query
        return base_query.options(
            rp.selectinload(RentalProperty.contacts)
            .selectinload(PropertyContact.contact)
            .selectinload(Contact.address),
            rp.selectinload(RentalProperty.address),
            pm.selectinload(PropertyManager.primary_contact).selectinload(Contact.address),
            pm.selectinload(PropertyManager.business_mailing_address),
            plat.selectinload(Platform.mailingAddress),
            plat.selectinload(Platform.registered_office_attorney_mailing_address),
            plat.selectinload(Platform.representatives).selectinload(PlatformRepresentative.contact),
            plat.selectinload(Platform.brands),
            sh.selectinload(StrataHotel.mailingAddress),
            sh.selectinload(StrataHotel.location),
            sh.selectinload(StrataHotel.registered_office_attorney_mailing_address),
            sh.selectinload(StrataHotel.representatives).selectinload(StrataHotelRepresentative.contact),
            sh.selectinload(StrataHotel.buildings).selectinload(StrataHotelBuilding.address),
        )

    @classmethod
    def compute_scope_hash(
        cls,
        updated_since: Optional[datetime],
        registration_numbers: Optional[list[str]],
    ) -> str:
        """Compute 16-character SHA-256 hash of normalized query parameters."""
        ts = updated_since.isoformat() if updated_since else ""
        nums = ",".join(n.strip() for n in registration_numbers if isinstance(n, str)) if registration_numbers else ""
        return hashlib.sha256(f"ts={ts}|nums={nums}".encode("utf-8")).hexdigest()[:16]

    @classmethod
    def generate_cursor(cls, position: dict[str, Any], scope_hash: str) -> str:
        """Generate HMAC-signed, Base64URL-encoded cursor token."""
        exp = datetime.now(timezone.utc) + timedelta(days=CURSOR_TTL_DAYS)
        payload = {
            "version": CURSOR_VERSION,
            "position": position,
            "scopeHash": scope_hash,
            "expiresAt": exp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        b64_payload = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        return f"{b64_payload}.{cls._sign_cursor_payload(b64_payload)}"

    @classmethod
    def decode_and_validate_cursor(cls, cursor_str: str, expected_scope_hash: str) -> dict[str, Any]:
        """Validate HMAC signature, expiration, and scopeHash, returning cursor position."""
        if not cursor_str or cursor_str.count(".") != 1:
            raise ValidationException("Invalid cursor format.")

        b64_payload, b64_sig = cursor_str.split(".")
        if not hmac.compare_digest(b64_sig, cls._sign_cursor_payload(b64_payload)):
            raise ValidationException("Invalid cursor signature or tampered token.")

        try:
            padded = b64_payload + "=" * (-len(b64_payload) % 4)
            data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        except Exception as e:
            raise ValidationException(f"Failed to decode cursor payload: {e}") from e

        if data.get("version") != CURSOR_VERSION:
            raise ValidationException(f"Unsupported cursor version: {data.get('version')}.")

        exp_str = data.get("expiresAt")
        if not isinstance(exp_str, str) or not exp_str:
            raise ValidationException("Invalid cursor expiry timestamp.")
        try:
            if datetime.now(timezone.utc) > cls._parse_timestamp(exp_str):
                raise ValidationException("Cursor has expired. Please re-run your query.")
        except ValidationException:
            raise
        except Exception as e:
            raise ValidationException("Invalid cursor expiry timestamp.") from e

        if data.get("scopeHash") != expected_scope_hash:
            raise ValidationException("Cursor filter scope does not match current request parameters.")

        pos = data.get("position")
        if not isinstance(pos, dict):
            raise ValidationException(INVALID_CURSOR_POSITION_MSG)
        return pos

    @staticmethod
    def parse_timestamp(ts_str: str) -> datetime:
        """Parse ISO-8601 date/date-time string and normalize to aware UTC."""
        if not isinstance(ts_str, str) or len(ts_str.strip()) < 10:
            raise ValidationException("Invalid timestamp format: expected ISO-8601 date or date-time.")
        try:
            dt = parser.isoparse(ts_str.strip())
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except Exception as e:
            raise ValidationException(f"Invalid timestamp format: {e}") from e

    @staticmethod
    def _parse_timestamp(ts_str: str) -> datetime:
        """Backward-compatible alias for parse_timestamp."""
        return RegistrationService.parse_timestamp(ts_str)

    @staticmethod
    def _sign_cursor_payload(b64_payload: str) -> str:
        """Compute URL-safe Base64 HMAC-SHA256 signature for cursor payload."""
        secret = current_app.config.get("SECRET_KEY", "default-strr-export-signing-secret").encode("utf-8")
        sig = hmac.new(secret, b64_payload.encode("ascii"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
