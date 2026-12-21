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
"""Service to interact with the applications model."""

import copy
import hashlib
from datetime import datetime, time, timedelta, timezone
from typing import Any, Optional

from flask import current_app
from sqlalchemy import func, tuple_
from sqlalchemy.orm import joinedload

from strr_api.enums.enum import ApplicationType, PaymentStatus, RegistrationStatus
from strr_api.exceptions import ValidationException
from strr_api.models import Application, Events, NoticeOfConsideration, Registration, User
from strr_api.models.application import ApplicationSerializer
from strr_api.models.dataclass import ApplicationSearch
from strr_api.models.rental import PropertyContact
from strr_api.services.email_service import EmailService
from strr_api.services.events_service import EventsService
from strr_api.services.gcp_storage_service import GCPStorageService
from strr_api.services.registration_service import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT, RegistrationService
from strr_api.services.user_service import UserService
from strr_api.utils.date_util import DateUtil

APPLICATION_TERMINAL_STATES = [
    Application.Status.FULL_REVIEW_APPROVED,
    Application.Status.PROVISIONALLY_APPROVED,
    Application.Status.AUTO_APPROVED,
    Application.Status.DECLINED,
    Application.Status.PROVISIONALLY_DECLINED,
]
APPLICATION_STATES_STAFF_ACTION = [
    Application.Status.FULL_REVIEW_APPROVED,
    Application.Status.PROVISIONALLY_APPROVED,
    Application.Status.DECLINED,
    Application.Status.PROVISIONALLY_DECLINED,
    Application.Status.ADDITIONAL_INFO_REQUESTED,
]
APPLICATION_UNPAID_STATES = [Application.Status.DRAFT, Application.Status.PAYMENT_DUE]
# A renewal in one of these statuses has extended the registration. Provisional approval (PROVISIONAL_REVIEW, and its
# NOC statuses) extends it at once, even though an examiner may still review it, so it counts as approved too.
RENEWAL_APPROVED_STATES = [
    Application.Status.FULL_REVIEW_APPROVED,
    Application.Status.PROVISIONALLY_APPROVED,
    Application.Status.AUTO_APPROVED,
    Application.Status.PROVISIONAL_REVIEW,
    Application.Status.PROVISIONAL_REVIEW_NOC_PENDING,
    Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED,
]
RENEWAL_DECLINED_STATES = [Application.Status.DECLINED, Application.Status.PROVISIONALLY_DECLINED]
# A renewal in any other status is still in progress, and blocks a new one
RENEWAL_FINISHED_STATES = RENEWAL_APPROVED_STATES + RENEWAL_DECLINED_STATES
APPLICATION_ASSIGN_STATES = [
    Application.Status.FULL_REVIEW,
    Application.Status.PROVISIONAL_REVIEW,
    Application.Status.PROVISIONAL,
    Application.Status.NOC_PENDING,
    Application.Status.NOC_EXPIRED,
    Application.Status.ADDITIONAL_INFO_REQUESTED,
    Application.Status.FULL_REVIEW_APPROVED,
    Application.Status.PROVISIONALLY_APPROVED,
    Application.Status.AUTO_APPROVED,
    Application.Status.DECLINED,
    Application.Status.PROVISIONAL_REVIEW_NOC_PENDING,
    Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED,
]


class ApplicationService:
    """Service to interact with the applications model."""

    @staticmethod
    def validate_user_is_assignee(user: User, application: Application) -> bool:
        """Validate that the current user is the assignee for the application."""
        if not UserService.is_strr_staff_or_system():
            return False
        return application.reviewer_id == user.id

    @staticmethod
    def serialize(application: Application) -> dict:
        """Returns application JSON."""
        app_dict = ApplicationSerializer.to_dict(application)
        # add number of existing host registrations
        if application.registration_type == Registration.RegistrationType.HOST:
            app_dict["header"]["existingHostRegistrations"] = ApplicationService.get_existing_host_registrations_count(
                app_dict
            )
        return app_dict

    @staticmethod
    def enrich_document_added_on_from_gcp(app_dict: dict) -> dict:
        """
        For application-stage docs with no addedOn, set addedOn from GCP blob creation time.
        Call this only when returning a single application (GET /applications/<id>), not when listing,
        to avoid N GCP calls per page.
        """
        registration_docs = app_dict.get("registration", {}).get("documents", [])
        for doc_item in registration_docs:
            if doc_item.get("addedOn"):
                continue
            file_key = doc_item.get("fileKey")
            if file_key:
                created_iso = GCPStorageService.get_registration_document_creation_time(file_key)
                if created_iso:
                    doc_item["addedOn"] = created_iso
        return app_dict

    @staticmethod
    def save_application(account_id: int, request_json: dict, application: Application) -> Application:
        """Saves an application to db."""
        user = UserService.get_or_create_user_in_context()
        application_type = request_json.get("header", {}).get("applicationType")
        if not application:
            application = Application()
            application.registration_type = request_json.get("registration", {}).get("registrationType")
            application.application_number = Application.generate_unique_application_number()
        application.payment_account = account_id
        application.submitter_id = user.id
        application.application_date = datetime.now(timezone.utc)
        application.type = application_type or ApplicationType.REGISTRATION.value
        application.application_json = request_json
        if application_type == ApplicationType.RENEWAL.value:
            application.registration_id = request_json.get("header", {}).get("registrationId")
        application.save()
        return application

    @staticmethod
    def list_applications(account_id: int, filter_criteria: ApplicationSearch) -> dict:
        """List all applications matching the search criteria."""
        UserService.get_or_create_user_in_context()
        is_examiner = UserService.is_strr_staff_or_system()
        paginated_result = Application.find_by_account(account_id, filter_criteria, is_examiner)
        search_results = []
        for item in paginated_result.items:
            search_results.append(ApplicationService.serialize(item))

        return {
            "page": filter_criteria.page,
            "limit": filter_criteria.limit,
            "applications": search_results,
            "total": paginated_result.total,
        }

    @staticmethod
    def get_application(application_number: str, account_id: Optional[int] = None) -> Application:
        """Get the application with the specified number."""
        UserService.get_or_create_user_in_context()
        application = Application.find_by_application_number(application_number)
        if application and ApplicationService.is_user_authorized_for_application(account_id, application.id):
            return application
        return None

    @staticmethod
    def is_user_authorized_for_application(account_id: int, application_id: int) -> bool:
        """Check the user authorization for an application."""
        if UserService.is_strr_staff_or_system():
            return True
        application = Application.get_application_by_account(account_id=account_id, application_id=application_id)
        if application:
            return True
        return False

    @staticmethod
    def update_application_payment_details_and_status(application: Application, invoice_details: dict) -> Application:
        """
        Updates the invoice details in the application. This method also updates the application status based on
        the invoice status.
        """
        if application.payment_status_code == "COMPLETED":
            return application

        application.invoice_id = invoice_details["id"]
        application.payment_account = invoice_details.get("paymentAccount", {}).get("accountId")
        application.payment_status_code = invoice_details.get("statusCode")

        if (
            application.status == Application.Status.DRAFT
            and application.payment_status_code == PaymentStatus.CREATED.value
        ):
            application.status = Application.Status.PAYMENT_DUE
            EventsService.save_event(
                event_type=Events.EventType.APPLICATION,
                event_name=Events.EventName.APPLICATION_SUBMITTED,
                application_id=application.id,
                visible_to_applicant=True,
            )
        else:
            if application.payment_status_code == PaymentStatus.COMPLETED.value:
                application.status = Application.Status.PAID
                application.payment_completion_date = (
                    datetime.fromisoformat(invoice_details.get("paymentDate"))
                    if invoice_details.get("paymentDate")
                    else datetime.utcnow()
                )
            elif application.payment_status_code == PaymentStatus.APPROVED.value:
                application.payment_status_code = PaymentStatus.COMPLETED.value
                application.status = Application.Status.PAID
                application.payment_completion_date = datetime.now(timezone.utc)

        application.save()

        if application.payment_status_code == PaymentStatus.COMPLETED.value:
            EventsService.save_event(
                event_type=Events.EventType.APPLICATION,
                event_name=Events.EventName.PAYMENT_COMPLETE,
                application_id=application.id,
            )
        return application

    @staticmethod
    def update_application_status(
        application: Application,
        application_status: Application.Status,
        reviewer: User,
        custom_content: Optional[str] = None,
        decision: Optional[str] = None,
        conditions_of_approval: Optional[dict] = None,
    ) -> Application:
        """Updates the application status. If the application status is approved, a new registration is created."""
        original_status = application.status
        was_set_aside = application.is_set_aside
        registration = None
        application.is_set_aside = False
        application.status = application_status
        if application_status == Application.Status.FULL_REVIEW_APPROVED:
            # Determine if we should update existing registration or create new one
            # Based on current logic, renewal application with provisional flow updates expiry date of registration
            should_update_existing = (
                application.type == ApplicationType.RENEWAL.value
                and application.registration_id
                and (
                    original_status
                    in [
                        Application.Status.PROVISIONAL_REVIEW,
                        Application.Status.PROVISIONAL_REVIEW_NOC_PENDING,
                        Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED,
                    ]
                    or (original_status in APPLICATION_TERMINAL_STATES and was_set_aside)
                )
            )

            if should_update_existing:
                registration = RegistrationService.get_registration_by_id(application.registration_id)
                if registration and application.type == ApplicationType.RENEWAL.value:
                    # Only recalc expiry if still expired (e.g. provisional had set old+365);
                    # if provisional already set TODAY+365, do not double-extend
                    if RegistrationService.is_registration_expired(registration):
                        RegistrationService.apply_renewal_expiry(registration)
            else:
                registration = RegistrationService.create_registration(
                    application.submitter_id, application.payment_account, application.application_json
                )
                application.registration_id = registration.id

            if registration:
                registration.reviewer_id = reviewer.id
                registration.decider_id = reviewer.id
                registration.save()

                event_name = (
                    Events.EventName.REGISTRATION_RENEWED
                    if application.type == ApplicationType.RENEWAL.value
                    else Events.EventName.REGISTRATION_CREATED
                )
                EventsService.save_event(
                    event_type=Events.EventType.REGISTRATION,
                    event_name=event_name,
                    application_id=application.id,
                    registration_id=registration.id,
                    visible_to_applicant=True,
                    user_id=reviewer.id,
                )

        if application_status == Application.Status.PROVISIONALLY_APPROVED:
            registration = application.registration

        if (
            application_status
            in [
                Application.Status.FULL_REVIEW_APPROVED,
                Application.Status.PROVISIONALLY_APPROVED,
            ]
            and conditions_of_approval is not None
            and registration
        ):
            RegistrationService.update_conditions_of_registration(
                registration,
                {"conditionsOfApproval": conditions_of_approval} if conditions_of_approval else {},
                reviewer.id,
            )

        if application_status == Application.Status.PROVISIONALLY_DECLINED and original_status in [
            Application.Status.PROVISIONAL_REVIEW_NOC_PENDING,
            Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED,
        ]:
            registration = application.registration
            if registration:
                registration.status = RegistrationStatus.CANCELLED.value
                registration.cancelled_date = datetime.now(timezone.utc)
                registration.save()
                EventsService.save_event(
                    event_type=Events.EventType.REGISTRATION,
                    event_name=Events.EventName.REGISTRATION_CANCELLED,
                    registration_id=registration.id,
                    user_id=reviewer.id,
                )

        if application.status in APPLICATION_TERMINAL_STATES:
            application.decision_date = datetime.utcnow()
        application.reviewer_id = reviewer.id
        application.decider_id = reviewer.id
        application.save()

        EventsService.save_event(
            event_type=Events.EventType.APPLICATION,
            event_name=ApplicationService._get_event_name(application.status),
            application_id=application.id,
            user_id=reviewer.id,
            details=f"Custom Email Content: {custom_content}" if custom_content else None,
        )

        if decision != "WITHDRAW":
            EmailService.send_application_status_update_email(application, custom_content)

        return application

    @staticmethod
    def _get_event_name(application_status: Application.Status) -> str:
        event_name = None
        if application_status == Application.Status.FULL_REVIEW_APPROVED:
            event_name = Events.EventName.MANUALLY_APPROVED
        elif application_status == Application.Status.DECLINED:
            event_name = Events.EventName.MANUALLY_DENIED
        elif application_status == Application.Status.PROVISIONALLY_DECLINED:
            event_name = Events.EventName.MANUALLY_DENIED
        elif application_status == Application.Status.ADDITIONAL_INFO_REQUESTED:
            event_name = Events.EventName.MORE_INFORMATION_REQUESTED
        elif application_status == Application.Status.PROVISIONALLY_APPROVED:
            event_name = Events.EventName.MANUALLY_APPROVED
        return event_name

    @staticmethod
    def search_applications(filter_criteria: ApplicationSearch) -> dict:
        """List all applications matching the search criteria."""
        paginated_result = Application.search_applications(filter_criteria)
        search_results = []
        for item in paginated_result.items:
            search_results.append(ApplicationService.serialize(item))

        return {
            "page": filter_criteria.page,
            "limit": filter_criteria.limit,
            "applications": search_results,
            "total": paginated_result.total,
        }

    @staticmethod
    def get_existing_host_registrations(application: Application) -> list[dict]:
        """Return all the existing host registrations for the host of the given application."""
        application_json = ApplicationService.serialize(application)
        contact_type = application_json.get("registration", {}).get("primaryContact", {}).get("contactType")
        # NOTE: contactType may not be set
        if contact_type == PropertyContact.ContactType.BUSINESS.value:
            # TODO: does not not have anything to compare against when the host is a business
            return []

        host_sin = application_json.get("registration", {}).get("primaryContact", {}).get("socialInsuranceNumber")
        if not host_sin:
            return []

        registrations = RegistrationService.find_all_by_host_sin(host_sin)
        return [RegistrationService.serialize(reg) for reg in registrations]

    @staticmethod
    def get_existing_host_registrations_count(application_dict: dict) -> int:
        """Return the count of existing host registrations for the host of the given application."""
        contact_type = application_dict.get("registration", {}).get("primaryContact", {}).get("contactType")
        # NOTE: contactType may not be set
        if contact_type == PropertyContact.ContactType.BUSINESS.value:
            # TODO: does not not have anything to compare against when the host is a business
            return 0

        host_sin = application_dict.get("registration", {}).get("primaryContact", {}).get("socialInsuranceNumber")
        if not host_sin:
            return 0

        return RegistrationService.find_all_by_host_sin(host_sin, True)

    @staticmethod
    def send_notice_of_consideration(application: Application, content: str, reviewer: User = None) -> Application:
        """Sends the notice of consideration."""
        notice_of_consideration = NoticeOfConsideration()
        notice_of_consideration.content = content
        notice_of_consideration.application_id = application.id
        notice_of_consideration.start_date = datetime.combine(
            DateUtil.now_as_legislation_timezone() + timedelta(days=1), time(0, 1, 0)
        )
        days = current_app.config.get("NOC_EXPIRY_DAYS", 8)
        notice_of_consideration.end_date = notice_of_consideration.start_date + timedelta(days=int(days))
        notice_of_consideration.save()
        application.status = (
            Application.Status.PROVISIONAL_REVIEW_NOC_PENDING
            if application.status == Application.Status.PROVISIONAL_REVIEW
            else Application.Status.NOC_PENDING
        )
        application.save()
        EmailService.send_notice_of_consideration_for_application(application)
        reviewer_id = reviewer.id if reviewer else None
        EventsService.save_event(
            event_type=Events.EventType.APPLICATION,
            event_name=Events.EventName.NOC_SENT,
            application_id=application.id,
            user_id=reviewer_id,
        )
        return application

    @staticmethod
    def update_document_list(application: Application, document: str, user: User) -> Application:
        """Updates the document list of an application."""
        application_json = copy.deepcopy(application.application_json)
        registration = application_json.get("registration", {})
        if "documents" not in registration:
            registration["documents"] = []
        registration["documents"].append(document)
        application_json["registration"] = registration
        application.application_json = application_json
        application.save()

        EventsService.save_event(
            event_type=Events.EventType.APPLICATION,
            event_name=Events.EventName.APPLICATION_DOCUMENT_UPLOADED,
            application_id=application.id,
            details=f"Document uploaded: {document.get('fileName', '')}",
            user_id=user.id,
            visible_to_applicant=True,
        )
        return application

    @staticmethod
    def assign_application(application: Application, reviewer_id: int) -> Application:
        """Updates the reviewer of an application."""
        application.reviewer_id = reviewer_id
        application.save()

        EventsService.save_event(
            event_type=Events.EventType.APPLICATION,
            event_name=Events.EventName.APPLICATION_REVIEWER_ASSIGNED,
            application_id=application.id,
            user_id=reviewer_id,
        )

        return application

    @staticmethod
    def unassign_application(application: Application, user_id: int) -> Application:
        """Unassigns the reviewer from an application."""
        application.reviewer_id = None
        application.save()

        EventsService.save_event(
            event_type=Events.EventType.APPLICATION,
            event_name=Events.EventName.APPLICATION_REVIEWER_UNASSIGNED,
            application_id=application.id,
            user_id=user_id,
        )

        return application

    @staticmethod
    def update_host_unit_address(application: Application, unit_address: dict, user: User) -> Application:
        """Updates the rental unit address for a host application."""
        original_address = application.application_json.get("registration", {}).get("unitAddress", {})
        previous_address_details = (
            f"Previous Address: Street Number={original_address.get('streetNumber', '')} "
            f"Street Name={original_address.get('streetName', '')}, "
            f"Street Additional={original_address.get('addressLineTwo', '')}, "
            f"City={original_address.get('city', '')}, Province={original_address.get('province', '')}, "
            f"Postal Code={original_address.get('postalCode', '')}"
        )
        application_json = copy.deepcopy(application.application_json)
        for key, value in unit_address.items():
            application_json["registration"]["unitAddress"][key] = value
        application.application_json = application_json
        application.save()
        EventsService.save_event(
            event_type=Events.EventType.APPLICATION,
            event_name=Events.EventName.HOST_APPLICATION_UNIT_ADDRESS_UPDATED,
            application_id=application.id,
            details=previous_address_details,
            user_id=user.id,
            visible_to_applicant=True,
        )
        return application

    @staticmethod
    def set_aside_decision(application: Application, set_aside_request: dict, user: User) -> Application:
        """Sets aside the decision for a host application."""
        application.is_set_aside = True
        application.save()

        EventsService.save_event(
            event_type=Events.EventType.APPLICATION,
            event_name=Events.EventName.APPLICATION_DECISION_SET_ASIDE,
            details="Application decision set aside",
            application_id=application.id,
            user_id=user.id,
            visible_to_applicant=True,
        )
        return application

    APPLICATION_UNIT_DETAIL_FIELDS = (
        "parcelIdentifier",
        "businessLicense",
        "businessLicenseExpiryDate",
        "blExemptReason",
        "propertyType",
        "ownershipType",
        "rentalUnitSpaceType",
        "hostResidence",
        "isUnitOnPrincipalResidenceProperty",
        "numberOfRoomsForRent",
        "strataHotelRegistrationNumber",
        "prExemptReason",
        "strataHotelCategory",
        "rentalUnitSetupOption",
        "hostType",
    )

    @staticmethod
    def _to_naive_utc(dt: datetime) -> datetime:
        """Convert an aware datetime to naive UTC matching BaseModel.modified/created.

        Naive inputs (including persisted Application.created/modified rows) are treated as UTC:
        all STRR Cloud Run services, jobs, and Cloud SQL databases run with TZ=UTC.
        """
        if dt.tzinfo is None:
            return dt
        return dt.astimezone(timezone.utc).replace(tzinfo=None)

    @staticmethod
    def _to_iso_z(dt: Optional[datetime]) -> Optional[str]:
        """Format a naive UTC or aware datetime as ISO-8601 UTC string with Z suffix.

        Naive timestamps are assumed UTC per the deployment TZ=UTC invariant.
        """
        if not dt:
            return None
        aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        return aware.isoformat().replace("+00:00", "Z")

    @classmethod
    def _project_application_unit_details(cls, raw_unit_details: Any) -> Optional[dict[str, Any]]:
        """Project a fixed, typed allowlist of unitDetails fields from application_json."""
        if not isinstance(raw_unit_details, dict):
            return None
        return {field: raw_unit_details.get(field) for field in cls.APPLICATION_UNIT_DETAIL_FIELDS}

    @classmethod
    def _serialize_application_for_query(cls, app: Application) -> dict[str, Any]:
        """Project an Application into the POST /applications:query response shape."""
        app_json = app.application_json if isinstance(app.application_json, dict) else {}
        reg_block = app_json.get("registration") if isinstance(app_json.get("registration"), dict) else {}
        reg_unit_details = reg_block.get("unitDetails")
        raw_unit_details = reg_unit_details if reg_unit_details is not None else app_json.get("unitDetails")
        effective_modified = app.modified or app.created

        return {
            "applicationNumber": app.application_number,
            "registrationId": app.registration_id,
            "registrationNumber": app.registration.registration_number if app.registration else None,
            "applicationDate": cls._to_iso_z(app.application_date),
            "updatedDate": cls._to_iso_z(effective_modified),
            "applicationType": app.type,
            "status": app.status,
            "unitDetails": cls._project_application_unit_details(raw_unit_details),
        }

    @classmethod
    def _apply_query_cursor(cls, query, sort_ts, cursor_pos: Optional[dict[str, Any]]):
        """Apply keyset seek predicate for (COALESCE(modified, created), id) cursor position."""
        if not cursor_pos:
            return query
        c_mod_str = cursor_pos.get("modified")
        c_app_id = cursor_pos.get("applicationId")
        if (
            not isinstance(c_mod_str, str)
            or not c_mod_str
            or not isinstance(c_app_id, int)
            or isinstance(c_app_id, bool)
        ):
            raise ValidationException("Invalid cursor position payload.")
        c_mod = cls._to_naive_utc(RegistrationService.parse_timestamp(c_mod_str))
        return query.filter(tuple_(sort_ts, Application.id) > (c_mod, c_app_id))

    @classmethod
    def execute_query(cls, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute paginated application query with keyset cursor and incremental updatedSince."""
        limit = payload.get("limit") if payload.get("limit") is not None else DEFAULT_PAGE_LIMIT
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > MAX_PAGE_LIMIT:
            raise ValidationException(f"Page limit must be an integer between 1 and {MAX_PAGE_LIMIT}.")

        has_registration = True if payload.get("hasRegistration") is None else bool(payload.get("hasRegistration"))
        updated_since_raw = payload.get("updatedSince")
        updated_since = (
            RegistrationService.parse_timestamp(updated_since_raw) if updated_since_raw is not None else None
        )

        ts_key = updated_since.isoformat() if updated_since else ""
        scope_hash = hashlib.sha256(f"app_query:reg={has_registration}|ts={ts_key}".encode("utf-8")).hexdigest()[:16]

        cursor_raw = payload.get("cursor")
        cursor_pos = (
            RegistrationService.decode_and_validate_cursor(cursor_raw, scope_hash) if cursor_raw is not None else None
        )

        sort_ts = func.coalesce(Application.modified, Application.created)
        query = Application.query.options(joinedload(Application.registration)).filter(
            Application.status != Application.Status.DRAFT.value,
            sort_ts.isnot(None),
        )
        if has_registration:
            query = query.filter(Application.registration_id.isnot(None))

        if updated_since:
            query = query.filter(sort_ts >= cls._to_naive_utc(updated_since))

        query = cls._apply_query_cursor(query, sort_ts, cursor_pos)
        rows = query.order_by(sort_ts.asc(), Application.id.asc()).limit(limit + 1).all()
        has_more = len(rows) > limit
        page = rows[:limit]

        items = [cls._serialize_application_for_query(app) for app in page]
        next_cursor = None
        if has_more and page:
            last_app = page[-1]
            last_ts = last_app.modified or last_app.created
            next_cursor = RegistrationService.generate_cursor(
                {"modified": cls._to_iso_z(last_ts), "applicationId": last_app.id},
                scope_hash,
            )

        return {"items": items, "nextCursor": next_cursor}
