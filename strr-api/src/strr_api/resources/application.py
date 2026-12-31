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

# pylint: disable=C0302, R0912, R0914
"""
STRR Application Resource.
"""

import logging
import traceback
from datetime import datetime, timezone
from http import HTTPStatus
from io import BytesIO
from typing import Optional

from flasgger import swag_from
from flask import Blueprint, current_app, g, jsonify, request, send_file
from flask_cors import cross_origin
from werkzeug.utils import secure_filename

from strr_api.common.auth import jwt
from strr_api.enums.enum import ApplicationType, ErrorMessage, RegistrationStatus, Role
from strr_api.exceptions import (
    AuthException,
    ExternalServiceException,
    ValidationException,
    error_response,
    exception_response,
)
from strr_api.models import Application as ApplicationModel
from strr_api.models import Registration
from strr_api.models.dataclass import ApplicationSearch
from strr_api.responses import AutoApprovalRecord, Events, LTSARecord
from strr_api.schemas.utils import validate
from strr_api.services import (
    ApplicationService,
    ApprovalService,
    DocumentService,
    EventsService,
    InteractionService,
    LtsaService,
    RegistrationService,
    UserService,
    strr_pay,
)
from strr_api.services.application_service import (
    APPLICATION_ASSIGN_STATES,
    APPLICATION_STATES_STAFF_ACTION,
    APPLICATION_TERMINAL_STATES,
    APPLICATION_UNPAID_STATES,
    RENEWAL_FINISHED_STATES,
)
from strr_api.services.examiner_note_service import ExaminerNoteNotAllowedException, ExaminerNoteService
from strr_api.utils.renewal_window import RenewalWindow
from strr_api.utils.user_context import UserContext
from strr_api.validators.DocumentUploadValidator import limit_document_upload_size, validate_document_upload
from strr_api.validators.RegistrationRequestValidator import validate_request

logger = logging.getLogger("api")
bp = Blueprint("applications", __name__)

VALID_SORT_FIELDS = ["application_date", "id", "application_number", "decision_date"]


def _parse_optional_bool_arg(param_name: str) -> Optional[bool]:
    """Parse an optional boolean query parameter ('true'/'false') or return None when omitted/empty."""
    raw_val = request.args.get(param_name, None)
    return raw_val.lower() == "true" if raw_val is not None and raw_val != "" else None


@bp.route("", methods=("POST",))
@bp.route("/<string:application_number>", methods=["POST", "PUT"])
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def create_application(application_number: Optional[str] = None):
    """
    Create a STRR application.
    ---
    tags:
      - application
    parameters:
      - in: header
        name: Account-Id
        required: true
        type: string
        description: SBC account id (string). Required for applicant application create and update; must match the account that owns the registration / application rows.
        default: "1500014996"
      - in: body
        name: body
        required: true
        description: >
          Registration or renewal JSON. For `renewal`, set `header.applicationType` to `renewal` and
          include `header.registrationId`. Final (non-draft) submits require a full payload consistent
          with `tests/mocks/json/host_registration.json` (or the equivalent platform/strata fixture).
        schema:
          type: object
          example:
            header:
              applicationType: renewal
              registrationId: 15000
              paymentMethod: DIRECT_PAY
    responses:
      200:
        description: Application created or updated; JSON body is serialized application.
      400:
        description: >
          Validation or business rule failure (e.g. missing registrationId for renewal, or a renewal created
          or submitted before its renewal period starts, errorCode RENEWAL_WINDOW_NOT_OPEN, where a new renewal is
          refused even as a draft; or a renewal created or submitted after its renewal period ends, errorCode
          RENEWAL_WINDOW_CLOSED, likewise even as a draft).
      401:
        description: Unauthorized.
      404:
        description: Application not found (when path includes application_number).
      409:
        description: >
          Renewal conflict — a renewal is started (pathless POST) or a renewal draft is submitted when another
          renewal that is neither approved (provisionally or in full) nor declined already exists for the same
          registration and Account-Id (errorCode RENEWAL_ALREADY_IN_PROGRESS). Saving a draft isn't checked.
      402:
        description: Payment required (e.g. invoice creation failed on final submit).
      502:
        description: Bad gateway / external service failure.
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        is_draft = request.headers.get("isDraft", False)

        json_input = request.get_json()
        header_json = json_input.setdefault("header", {}) if isinstance(json_input, dict) else {}
        application_type = header_json.get("applicationType")
        registration_id = header_json.get("registrationId")
        if registration_id is not None:
            try:
                registration_id = int(registration_id)
            except (TypeError, ValueError):
                return error_response(
                    message=ErrorMessage.REGISTRATION_ID_NOT_INTEGER.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                )

        application = None
        if application_number:
            application = ApplicationService.get_application(
                application_number=application_number, account_id=account_id
            )
            if not application:
                return error_response(HTTPStatus.NOT_FOUND, ErrorMessage.APPLICATION_NOT_FOUND.value)
            if application.status != ApplicationModel.Status.DRAFT:
                return error_response(
                    message=ErrorMessage.APPLICATION_NOT_MODIFIABLE.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                )

        existing_registration_id = application.registration_id if application else None

        if application_type == ApplicationType.RENEWAL.value:
            if registration_id is None:
                return error_response(
                    message=ErrorMessage.REGISTRATION_ID_REQUIRED.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                )

            # An existing application must already be a renewal of this registration, whether it's saved by PUT or
            # POST; otherwise a regular draft could be turned into a renewal past the window and in-progress checks
            if application is not None and existing_registration_id != registration_id:
                return error_response(
                    message=ErrorMessage.REGISTRATION_ID_MISMATCH.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                )

            registration = RegistrationService.get_registration(account_id=account_id, registration_id=registration_id)
            if not registration:
                return error_response(
                    message=ErrorMessage.REGISTRATION_NOT_FOUND.value,
                    http_status=HTTPStatus.NOT_FOUND,
                )
            if registration.status == RegistrationStatus.CANCELLED:
                return error_response(
                    message=ErrorMessage.REGISTRATION_RENEWAL_NOT_ALLOWED.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                )

            renewal_window = RenewalWindow.for_registration(registration)
            # A new renewal can't be started before its window opens, even as a draft; an existing draft can't be
            # submitted before then either
            if renewal_window.is_not_yet_open and (application is None or not is_draft):
                return error_response(
                    message=ErrorMessage.RENEWAL_WINDOW_NOT_OPEN.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                    error_code="RENEWAL_WINDOW_NOT_OPEN",
                )
            # The same applies after the window closes
            if renewal_window.is_closed and (application is None or not is_draft):
                return error_response(
                    message=ErrorMessage.RENEWAL_WINDOW_CLOSED.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                    error_code="RENEWAL_WINDOW_CLOSED",
                )

            # Check when a renewal is started, and again when a draft is submitted, because submitting creates an
            # invoice and the draft may predate the renewal now in progress. Saving a draft isn't checked.
            if application is None or not is_draft:
                # A provisionally approved renewal has extended the registration, so it doesn't block the next one
                finished_status_values = tuple(s.value for s in RENEWAL_FINISHED_STATES)
                conflicting = ApplicationModel.find_non_terminal_renewal_for_payment_account(
                    account_id,
                    registration_id,
                    finished_status_values,
                    exclude_application_id=application.id if application else None,
                )
                if conflicting:
                    logger.info(
                        "STRR renewal create or submit returned 409: a non-terminal renewal already exists for this "
                        "registration and payment account. "
                        "registration_id=%s payment_account=%s existing_renewal_id=%s "
                        "existing_application_number=%s existing_renewal_status=%s error_code=RENEWAL_ALREADY_IN_PROGRESS",
                        registration_id,
                        account_id,
                        conflicting.id,
                        conflicting.application_number,
                        conflicting.status,
                    )
                    return error_response(
                        message=ErrorMessage.RENEWAL_APPLICATION_ALREADY_IN_PROGRESS.value,
                        http_status=HTTPStatus.CONFLICT,
                        error_code="RENEWAL_ALREADY_IN_PROGRESS",
                    )

        # Validate only the final submissions
        if not is_draft:
            [valid, errors] = validate(json_input, "registration")
            if not valid:
                return error_response(
                    message=ErrorMessage.INVALID_REQUEST.value, http_status=HTTPStatus.BAD_REQUEST, errors=errors
                )
            validate_request(json_input)

        application = ApplicationService.save_application(account_id, json_input, application)

        if not is_draft:
            invoice_details = strr_pay.create_invoice(jwt, account_id, application=application)
            if not invoice_details:
                return error_response(
                    message=ErrorMessage.INVOICE_CREATION_ERROR.value,
                    http_status=HTTPStatus.PAYMENT_REQUIRED,
                )
            application = ApplicationService.update_application_payment_details_and_status(application, invoice_details)

        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except ValidationException as validation_exception:
        return exception_response(validation_exception)
    except ExternalServiceException as service_exception:
        return exception_response(service_exception)


@bp.route("", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_applications():
    """
    Gets All applications matching the search criteria.
    ---
    tags:
      - application
    parameters:
      - in: header
        name: Account-Id
        required: true
        type: string
      - in: query
        name: sortBy
        type: string
        default: id
        description: Field to sort by (e.g., application_date, id, status)
      - in: query
        name: sortOrder
        type: string
        enum: [asc, desc]
        default: desc
        description: Sort order (ascending or descending)
      - in: query
        name: assignee
        type: string
        description: Assignee Filter
      - in: query
        name: requirement
        type: array
        items:
          type: string
        description: Requirement filter
      - in: query
        name: recordNumber
        type: string
        description: Application or Registration Number filter
      - in: query
        name: registrationType
        type: array
        items:
          type: string
          enum: [HOST, PLATFORM, STRATA_HOTEL]
        description: Registration type filter
      - in: query
        name: registrationStatus
        type: array
        items:
          type: string
          enum: [ACTIVE, EXPIRED, SUSPENDED, CANCELLED]
        description: Registration status filter
      - in: query
        name: status
        type: array
        items:
          type: string
        description: Application status filter
      - in: query
        name: page
        type: integer
        default: 1
        description: Page number for pagination
      - in: query
        name: limit
        type: integer
        default: 50
        description: Number of results per page
      - in: query
        name: includeDraftRegistration
        type: boolean
        default: true
        description: Include draft registration applications
      - in: query
        name: includeDraftRenewal
        type: boolean
        default: true
        description: Include draft renewal applications
      - in: query
        name: applicationsOnly
        type: boolean
        default: false
        description: When true, exclude all applications that have an associated registration (including renewals). For split dashboard applications table.
    responses:
      200:
        description:
      401:
        description:
      502:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        status_values = request.args.getlist("status")
        page = request.args.get("page", 1)
        limit = request.args.get("limit", 50)
        registration_types = request.args.getlist("registrationType")
        registration_statuses = request.args.getlist("registrationStatus")
        record_number = request.args.get("recordNumber", None)
        sort_by = request.args.get("sortBy", "id")
        sort_order = request.args.get("sortOrder", "desc")
        assignee = request.args.get("assignee", None)
        requirements = request.args.getlist("requirement", None)
        include_draft_registration = request.args.get("includeDraftRegistration", "true").lower() == "true"
        include_draft_renewal = request.args.get("includeDraftRenewal", "true").lower() == "true"
        applications_only = request.args.get("applicationsOnly", "false").lower() == "true"
        local_gov = request.args.get("localGov", None) or None
        has_email_failure = _parse_optional_bool_arg("hasEmailFailure")
        if sort_by not in VALID_SORT_FIELDS:
            sort_by = "id"
        if sort_order not in ["asc", "desc"]:
            sort_order = "desc"
        filter_criteria = ApplicationSearch(
            statuses=status_values,
            page=int(page),
            limit=int(limit),
            registration_types=registration_types,
            registration_statuses=registration_statuses,
            record_number=record_number,
            sort_by=sort_by,
            sort_order=sort_order,
            assignee=assignee,
            requirements=requirements,
            include_draft_registration=include_draft_registration,
            include_draft_renewal=include_draft_renewal,
            applications_only=applications_only,
            local_gov=local_gov,
            has_email_failure=has_email_failure,
        )
        application_list = ApplicationService.list_applications(account_id, filter_criteria=filter_criteria)
        return jsonify(application_list), HTTPStatus.OK

    except ExternalServiceException as service_exception:
        return exception_response(service_exception)


@bp.route("/<application_number>", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_application_details(application_number):
    """
    Get application details
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)
        app_dict = ApplicationService.serialize(application)
        # Only fetch GCP blob creation times when viewing a single application (not when listing)
        ApplicationService.enrich_document_added_on_from_gcp(app_dict)
        return jsonify(app_dict), HTTPStatus.OK
    except AuthException as auth_exception:
        return exception_response(auth_exception)


@bp.route("/<application_number>", methods=("DELETE",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def delete_application(application_number):
    """
    Deletes an application if it is in DRAFT state
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)
        if application.status != ApplicationModel.Status.DRAFT:
            return error_response(
                message=ErrorMessage.APPLICATION_CANNOT_BE_DELETED.value,
                http_status=HTTPStatus.BAD_REQUEST,
            )
        application.delete()
        return jsonify({}), HTTPStatus.NO_CONTENT
    except AuthException as auth_exception:
        return exception_response(auth_exception)


@bp.route("/<application_number>/payment-details", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def update_application_payment_details(application_number):
    """
    Updates the invoice status of a STRR Application.
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
      - in: path
        name: invoice_id
        type: integer
        required: true
        description: ID of the invoice
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
      404:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        if not account_id:
            return error_response(
                message="Account Id is missing.",
                http_status=HTTPStatus.BAD_REQUEST,
            )
        application = ApplicationService.get_application(application_number, account_id)
        if not application:
            raise AuthException()
        invoice_details = strr_pay.get_payment_details_by_invoice_id(
            jwt, application.payment_account, application.invoice_id
        )
        application = ApplicationService.update_application_payment_details_and_status(application, invoice_details)
        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except ExternalServiceException as service_exception:
        return exception_response(service_exception)
    except AuthException as auth_exception:
        return exception_response(auth_exception)


@bp.route("/<application_number>/ltsa", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def get_application_ltsa(application_number):
    """
    Get application LTSA records
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
    """

    try:
        application = ApplicationService.get_application(application_number)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)
        application_id = application.id
        records = LtsaService.get_application_ltsa_records(application_id=application_id)
        return (
            jsonify([LTSARecord.from_db(record).model_dump(mode="json") for record in records]),
            HTTPStatus.OK,
        )
    except Exception as exception:
        return exception_response(exception)


@bp.route("/<application_number>/auto-approval-records", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def get_application_auto_approval_records(application_number):
    """
    Get application auto approval records
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
    """

    try:
        application = ApplicationService.get_application(application_number)
        if not application:
            return error_response(HTTPStatus.NOT_FOUND, ErrorMessage.APPLICATION_NOT_FOUND.value)
        application_id = application.id
        records = ApprovalService.get_approval_records_for_application(application_id)
        return (
            jsonify([AutoApprovalRecord.from_db(record).model_dump(mode="json") for record in records]),
            HTTPStatus.OK,
        )
    except Exception as exception:
        return exception_response(exception)


@bp.route("/<application_number>/events", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_application_events(application_number):
    """
    Get application events.
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        applicant_visible_events_only = True
        include_interaction_delivery = request.args.get("include_interaction_delivery", "false").lower() == "true"
        UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if UserService.is_strr_staff_or_system():
            account_id = None
            applicant_visible_events_only = False
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            return error_response(HTTPStatus.NOT_FOUND, ErrorMessage.APPLICATION_NOT_FOUND.value)
        application_id = application.id

        records = EventsService.fetch_application_events(application_id, applicant_visible_events_only)
        response_events = [Events.from_db(record).model_dump(mode="json") for record in records]
        if include_interaction_delivery:
            response_events.extend(InteractionService.filing_history_rows_for_application(application_id))
            response_events.sort(key=lambda event: event.get("createdDate") or "")
        return (
            jsonify(response_events),
            HTTPStatus.OK,
        )
    except Exception as exception:
        logger.exception(exception)
        return error_response(
            message=ErrorMessage.PROCESSING_ERROR.value,
            http_status=HTTPStatus.INTERNAL_SERVER_ERROR,
        )


@bp.route("/<application_number>/notes", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def get_application_notes(application_number):
    """
    List examiner notes for an application (staff only).
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application number
    responses:
      200:
        description: applicationNumber, truncated, notes (newest first, max 500)
      401:
        description:
      403:
        description: Not STRR staff
      404:
        description: Application not found
    """
    try:
        application = ApplicationService.get_application(application_number=application_number, account_id=None)
        if not application:
            return error_response(HTTPStatus.NOT_FOUND, ErrorMessage.APPLICATION_NOT_FOUND.value)
        notes, truncated = ExaminerNoteService.list_by_application_id(application.id)
        logger.info(
            "Listed %d examiner notes for application_id=%s (number=%s), truncated=%s",
            len(notes),
            application.id,
            application.application_number,
            truncated,
        )
        return (
            jsonify(ExaminerNoteService.build_application_list_response(application, notes, truncated)),
            HTTPStatus.OK,
        )
    except Exception as exception:
        logger.exception(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<application_number>/notes", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def create_application_note(application_number):
    """
    Create an examiner note on an application (staff only).
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application number
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - text
          properties:
            text:
              type: string
              description: Plain-text note (1-1000 characters after trim)
    responses:
      201:
        description: Note created (id, text, authorUserId, authorUsername, createdAt)
      400:
        description: Invalid note text
      401:
        description:
      403:
        description: Not STRR staff
      404:
        description: Application not found
      422:
        description: Application linked to registration, or status outside active examination
    """
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if not user:
            raise AuthException()
        application = ApplicationService.get_application(application_number=application_number, account_id=None)
        if not application:
            return error_response(HTTPStatus.NOT_FOUND, ErrorMessage.APPLICATION_NOT_FOUND.value)
        json_input = request.get_json(silent=True) or {}
        note = ExaminerNoteService.create_application_note(application, user, json_input.get("text"))
        current_app.logger.info(
            "Created examiner note id=%s for application_id=%s (number=%s) by user=%s",
            note.id,
            application.id,
            application.application_number,
            user.username,
        )
        return jsonify(ExaminerNoteService.serialize(note)), HTTPStatus.CREATED
    except ExaminerNoteNotAllowedException as not_allowed:
        return error_response(http_status=not_allowed.status_code, message=not_allowed.message)
    except ValidationException as validation_exception:
        return exception_response(validation_exception)
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except Exception as exception:
        logger.exception(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<application_number>/status", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value])
def update_application_status(application_number):
    """
    Update application status.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
      404:
        description:
    """

    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        json_input = request.get_json(silent=True)
        [valid, errors] = validate(json_input, "application_status_update")
        if not valid:
            return error_response(
                message=ErrorMessage.INVALID_REQUEST.value, http_status=HTTPStatus.BAD_REQUEST, errors=errors
            )
        status = json_input.get("status")
        custom_content = json_input.get("emailContent")
        decision = json_input.get("decision")
        conditions_of_approval = json_input.get("conditionsOfApproval")
        if not status or status.upper() not in APPLICATION_STATES_STAFF_ACTION:
            return error_response(
                message=ErrorMessage.INVALID_APPLICATION_STATUS.value,
                http_status=HTTPStatus.BAD_REQUEST,
            )
        application = ApplicationService.get_application(application_number)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)
        if application.status in APPLICATION_TERMINAL_STATES and not application.is_set_aside:
            return error_response(
                message=ErrorMessage.APPLICATION_TERMINAL_STATE.value,
                http_status=HTTPStatus.BAD_REQUEST,
            )

        # Validate that the current user is the assignee
        if not ApplicationService.validate_user_is_assignee(user, application):
            return error_response(
                message="Only the assigned examiner can perform this action",
                http_status=HTTPStatus.FORBIDDEN,
            )

        # Renewal specific check
        if application.type == ApplicationType.RENEWAL.value:
            reg_id = application.registration_id
            if reg_id is None:
                return error_response(
                    message=ErrorMessage.RENEWAL_APPLICATION_NO_REGISTRATION_ID.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                )
            registration = RegistrationService.get_registration_by_id(reg_id)
            if not registration:
                return error_response(
                    message=ErrorMessage.REGISTRATION_NOT_FOUND.value,
                    http_status=HTTPStatus.NOT_FOUND,
                )
            if registration.status == RegistrationStatus.CANCELLED:
                return error_response(
                    message=ErrorMessage.REGISTRATION_RENEWAL_NOT_ALLOWED.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                )

        application = ApplicationService.update_application_status(
            application, status.upper(), user, custom_content, decision, conditions_of_approval
        )
        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except Exception as exception:
        logger.error(exception)
        logger.error(traceback.format_exc())
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<application_number>/str-address", methods=("PATCH",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def update_unit_address(application_number):
    """
    Update the rental unit address for a host application.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
      - in: body
        name: body
        schema:
          type: object
          properties:
            unitAddress:
              type: object
              description: Updated unit address details
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
      500:
        description:
    """
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        json_input = request.get_json()

        [valid, errors] = validate(json_input, "host_update_address")
        if not valid:
            return error_response(
                message=ErrorMessage.INVALID_REQUEST.value, http_status=HTTPStatus.BAD_REQUEST, errors=errors
            )

        unit_address = json_input.get("unitAddress")
        application = ApplicationService.get_application(application_number)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)
        if application.registration_type != Registration.RegistrationType.HOST:
            return error_response(
                message="Unit address update is only allowed for Host registration type",
                http_status=HTTPStatus.BAD_REQUEST,
            )
        application = ApplicationService.update_host_unit_address(application, unit_address, user)
        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except Exception as exception:
        logger.error(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<application_number>/documents", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@limit_document_upload_size
def upload_registration_supporting_document(application_number):
    """
    Upload a supporting document for a STRR application.
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
      - name: file
        in: formData
        type: file
        required: true
        description: The file to upload
    consumes:
      - multipart/form-data
    responses:
      201:
        description:
      400:
        description:
      401:
        description:
      403:
        description:
      502:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        file = validate_document_upload(request.files)
        document_type = request.form.get("documentType", "OTHERS")
        token_info = getattr(g, "jwt_oidc_token_info", {}) or {}

        # only allow upload for registrations that belong to the user
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            raise AuthException()

        filename = secure_filename(file.filename)

        document = DocumentService.upload_document(
            filename,
            file.content_type,
            file.read(),
            metadata={
                "upload_source": "application",
                "account_id": account_id,
                "entity_id": application.id,
                "application_number": application.application_number,
                "document_type": document_type,
                "upload_step": "application_supporting_document",
                "uploaded_by": token_info.get("username") or token_info.get("preferred_username"),
                "uploaded_by_idp_userid": token_info.get("idp_userid"),
                "uploaded_by_login_source": token_info.get("loginSource"),
            },
        )
        return jsonify(document), HTTPStatus.CREATED
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except ValidationException as auth_exception:
        return exception_response(auth_exception)
    except ExternalServiceException as service_exception:
        return exception_response(service_exception)


@bp.route("/<application_number>/documents", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@limit_document_upload_size
def update_registration_supporting_document(application_number):
    """
    Upload a supporting document for a STRR application.
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
      - name: file
        in: formData
        type: file
        required: true
        description: The file to upload
    consumes:
      - multipart/form-data
    responses:
      200:
        description:
      400:
        description:
      401:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        file = validate_document_upload(request.files)
        document_type = request.form.get("documentType", "")
        upload_step = request.form.get("uploadStep", "")
        upload_date = request.form.get("uploadDate", "")

        # only allow upload for registrations that belong to the user
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            raise AuthException()

        if application.registration_id is not None:
            return error_response(
                http_status=HTTPStatus.BAD_REQUEST,
                message="This application is linked to a registration. Upload documents on the registration instead.",
            )

        filename = secure_filename(file.filename)

        document = DocumentService.upload_document(
            filename,
            file.content_type,
            file.read(),
            metadata={
                "upload_source": "application",
                "entity_id": application.id,
                "application_number": application.application_number,
                "document_type": document_type,
                "upload_step": upload_step,
            },
        )
        document["documentType"] = document_type
        document["uploadStep"] = upload_step
        # Store upload date for application-stage docs (no registration yet, so not in documents table)
        now_iso = datetime.now(timezone.utc).isoformat()
        document["uploadDate"] = upload_date if upload_date else now_iso
        document["addedOn"] = now_iso

        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        application = ApplicationService.update_document_list(application=application, document=document, user=user)

        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except ValidationException as auth_exception:
        return exception_response(auth_exception)
    except ExternalServiceException as service_exception:
        return exception_response(service_exception)


@bp.route("/<application_number>/documents/<file_key>", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_document(application_number, file_key):
    """
    Get document.
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
      - in: path
        name: file_key
        type: string
        required: true
        description: File key from the upload document response
    responses:
      204:
        description:
      401:
        description:
      403:
        description:
      502:
        description:
    """

    try:
        # only allow fetch for applications that belong to the user
        account_id = request.headers.get("Account-Id", None)
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            raise AuthException()
        application_documents = [
            doc
            for doc in application.application_json.get("registration", {}).get("documents", [])
            if doc.get("fileKey") == file_key
        ]
        if not application_documents:
            return error_response(http_status=HTTPStatus.BAD_REQUEST, message=ErrorMessage.DOCUMENT_NOT_FOUND.value)
        document = application_documents[0]
        file_content = DocumentService.get_file_by_key(file_key)
        return send_file(
            BytesIO(file_content),
            as_attachment=True,
            download_name=document.get("fileName"),
            mimetype=document.get("fileType"),
        )
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)


@bp.route("/<application_number>/documents/<file_key>", methods=("DELETE",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def delete_document(application_number, file_key):
    """
    Delete document.
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
      - in: path
        name: file_key
        type: string
        required: true
        description: File key from the upload document response
    responses:
      204:
        description:
      401:
        description:
      403:
        description:
      502:
        description:
    """

    try:
        # only allow upload for registrations that belong to the user
        account_id = request.headers.get("Account-Id", None)
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            raise AuthException()

        DocumentService.delete_document(file_key)
        return "", HTTPStatus.NO_CONTENT
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)


@bp.route("/<application_number>/payment/receipt", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_payment_receipt(application_number):
    """
    Get application payment receipt.
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            raise AuthException()

        if application.status in APPLICATION_UNPAID_STATES:
            return error_response(ErrorMessage.APPLICATION_NOT_PAID.value, HTTPStatus.BAD_REQUEST)
        return strr_pay.get_payment_receipt(jwt, application)
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)


@bp.route("/search", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def search_applications():
    """
    Search Applications.
    ---
    tags:
      - examiner
    parameters:
      - in: query
        name: status
        type: array
        items:
          type: string
          enum: [PAYMENT_DUE, PAID, AUTO_APPROVED, PROVISIONALLY_APPROVED, FULL_REVIEW_APPROVED, PROVISIONAL_REVIEW, DECLINED]  # noqa: E501
        description: Application Status Filter.
      - in: query
        name: text
        type: string
        minLength: 3
        description: Search text.
      - in: query
        name: page
        type: integer
        default: 1
      - in: query
        name: limit
        type: integer
        default: 50
      - in: query
        name: recordNumber
        type: string
        description: Application or Registration Number filter
      - in: query
        name: registrationStatus
        type: array
        items:
          type: string
          enum: [ACTIVE, EXPIRED, SUSPENDED, CANCELLED]
        description: Registration status filter
      - in: query
        name: registrationType
        type: array
        items:
          type: string
          enum: [HOST, PLATFORM, STRATA_HOTEL]
        description: Registration type filter
      - in: query
        name: sortBy
        type: string
        default: id
        description: Field to sort by (e.g., application_date, id, status)
      - in: query
        name: sortOrder
        type: string
        enum: [asc, desc]
        default: desc
        description: Sort order (ascending or descending)
      - in: query
        name: assignee
        type: string
        description: Assignee Filter
      - in: query
        name: requirement
        type: array
        items:
          type: string
        description: Requirement filter
      - in: query
        name: localGov
        type: string
        description: Local government (jurisdiction) filter
    responses:
      200:
        description:
      401:
        description:
    """

    try:
        UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        search_text = request.args.get("text", None)
        status_values = request.args.getlist("status")
        page = request.args.get("page", 1)
        limit = request.args.get("limit", 50)
        record_number = request.args.get("recordNumber", None)
        registration_statuses = request.args.getlist("registrationStatus")
        registration_types = request.args.getlist("registrationType")
        sort_by = request.args.get("sortBy", "id")
        sort_order = request.args.get("sortOrder", "desc")
        assignee = request.args.get("assignee", None)
        requirements = request.args.getlist("requirement", None)
        local_gov = request.args.get("localGov", None) or None
        has_email_failure = _parse_optional_bool_arg("hasEmailFailure")
        if sort_by not in VALID_SORT_FIELDS:
            sort_by = "id"
        if sort_order not in ["asc", "desc"]:
            sort_order = "desc"
        if search_text and len(search_text) < 3:
            return error_response(HTTPStatus.BAD_REQUEST, "Search term must be at least 3 characters long.")

        filter_criteria = ApplicationSearch(
            statuses=status_values,
            page=int(page),
            limit=int(limit),
            search_text=search_text,
            record_number=record_number,
            registration_statuses=registration_statuses,
            registration_types=registration_types,
            sort_by=sort_by,
            sort_order=sort_order,
            assignee=assignee,
            requirements=requirements,
            local_gov=local_gov,
            has_email_failure=has_email_failure,
        )

        application_list = ApplicationService.search_applications(filter_criteria=filter_criteria)
        return jsonify(application_list), HTTPStatus.OK
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)


@bp.route("/:query", methods=("POST", "QUERY"))
@bp.route("/query", methods=("POST", "QUERY"))
@cross_origin(origin="*")
@jwt.requires_auth
def query_applications():
    """
    Query historical and renewal applications.
    Supports incremental CDC synchronization (updatedSince) and keyset cursor pagination
    for authorized callers with strr.registrations:export capability.
    ---
    tags:
      - applications
    parameters:
      - in: body
        name: body
        schema:
          type: object
    responses:
      200:
        description: List of application query snapshots with nextCursor.
      400:
        description: Invalid request parameters or cursor token.
      401:
        description: Authentication required.
      403:
        description: Forbidden without strr.registrations:export capability.
    """
    try:
        UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)

        user_context = UserContext()
        if not user_context.can_export_registrations():
            return error_response(
                http_status=HTTPStatus.FORBIDDEN,
                message="Application export feed requires 'strr.registrations:export' capability.",
            )

        raw_json = request.get_json(silent=True)
        if raw_json is None:
            if request.get_data(as_text=True).strip():
                return error_response(
                    http_status=HTTPStatus.BAD_REQUEST,
                    message="Invalid JSON request payload.",
                )
            request_json = {}
        else:
            request_json = raw_json

        valid, schema_errors = validate(request_json, "application_query")
        if not valid:
            return error_response(
                http_status=HTTPStatus.BAD_REQUEST,
                message="Invalid request payload structure.",
                errors=schema_errors,
            )

        result = ApplicationService.execute_query(request_json)
        return jsonify(result), HTTPStatus.OK
    except ValidationException as val_err:
        logger.warning("Application query validation error: %s", val_err)
        return error_response(http_status=HTTPStatus.BAD_REQUEST, message=str(val_err))
    except AuthException as auth_err:
        return exception_response(auth_err)
    except ExternalServiceException as ext_err:
        return exception_response(ext_err)
    except Exception as exception:  # noqa: B902
        logger.exception("Error executing application query: %s", exception)
        return error_response(
            http_status=HTTPStatus.INTERNAL_SERVER_ERROR,
            message="An internal error occurred while querying applications.",
        )


@bp.route("/<application_number>/host/related-registrations", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def get_related_registrations(application_number: str):
    """
    Get existing host registrations for the application number.
    ---
    tags:
      - application, registration
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id", None)
        application = ApplicationService.get_application(application_number=application_number, account_id=account_id)
        if not application:
            raise AuthException()

        if application.registration_type != Registration.RegistrationType.HOST:
            raise ValidationException(message="This application is an invalid registration type for this endpoint.")

        existing_host_registrations = ApplicationService.get_existing_host_registrations(application)
        return jsonify(existing_host_registrations), HTTPStatus.OK
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except ValidationException as validation_exception:
        return exception_response(validation_exception)
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)


@bp.route("/<application_number>/notice-of-consideration", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def send_notice_of_consideration(application_number: str):
    """
    Send a Notice of consideration for the specified application.
    ---
    tags:
      - application
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
    """
    try:
        reviewer = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        json_input = request.get_json()
        content = json_input.get("content", "").strip()
        if not content:
            return error_response(
                message=ErrorMessage.INVALID_NOC_CONTENT.value,
                http_status=HTTPStatus.BAD_REQUEST,
            )
        application = ApplicationService.get_application(application_number)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)

        if not ApplicationService.validate_user_is_assignee(reviewer, application):
            return error_response(
                message="Only the assigned examiner can send notice of consideration",
                http_status=HTTPStatus.FORBIDDEN,
            )

        application = ApplicationService.send_notice_of_consideration(application, content, reviewer)
        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except Exception:
        logger.error("Error in sending NoC: ", exc_info=True)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<application_number>/assign", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def assign_application(application_number: str):
    """
    Update the reviewer of an application.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
    """
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if not user:
            raise AuthException()

        application = ApplicationService.get_application(application_number)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)
        if not application.status or application.status.upper() not in APPLICATION_ASSIGN_STATES:
            return error_response(
                message=ErrorMessage.APPLICATION_ASSIGN_STATUS.value,
                http_status=HTTPStatus.BAD_REQUEST,
            )

        application = ApplicationService.assign_application(application, user.id)
        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except Exception:
        logger.error("Error assigning application reviewer: ", exc_info=True)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<application_number>/decision/set-aside", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def set_aside_decision(application_number):
    """
    Sets aside the decision for an application.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
      - in: body
        name: body
        schema:
          type: object
          properties:
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
      500:
        description:
    """
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        request_json = request.get_json()
        application = ApplicationService.get_application(application_number)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)
        if not ApplicationService.validate_user_is_assignee(user, application):
            return error_response(
                message="Only the assigned examiner can set aside the decision",
                http_status=HTTPStatus.FORBIDDEN,
            )
        application = ApplicationService.set_aside_decision(application, request_json, user)
        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except Exception as exception:
        logger.error(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<application_number>/unassign", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def unassign_application(application_number: str):
    """
    Unassign the reviewer from an application.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: application_number
        type: string
        required: true
        description: Application Number
    responses:
      200:
        description:
      401:
        description:
    """
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if not user:
            raise AuthException()

        application = ApplicationService.get_application(application_number)
        if not application:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.APPLICATION_NOT_FOUND.value)
        if not application.status or application.status.upper() not in APPLICATION_ASSIGN_STATES:
            return error_response(
                message=ErrorMessage.APPLICATION_ASSIGN_STATUS.value,
                http_status=HTTPStatus.BAD_REQUEST,
            )
        if not application.reviewer_id:
            return error_response(
                message="Application is not assigned to any reviewer",
                http_status=HTTPStatus.BAD_REQUEST,
            )

        application = ApplicationService.unassign_application(application, user.id)
        return jsonify(ApplicationService.serialize(application)), HTTPStatus.OK
    except Exception:
        logger.error("Error unassigning application reviewer: ", exc_info=True)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/user/search", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def user_search_applications():
    """
    Search Applications for current user.
    ---
    tags:
      - application
    parameters:
      - in: query
        name: status
        type: array
        items:
          type: string
          enum: [DRAFT, PAYMENT_DUE, PAID, AUTO_APPROVED, PROVISIONALLY_APPROVED, FULL_REVIEW_APPROVED, PROVISIONAL_REVIEW, DECLINED]
        description: Application Status Filter.
      - in: query
        name: text
        type: string
        minLength: 3
        description: Search text.
      - in: query
        name: page
        type: integer
        default: 1
      - in: query
        name: limit
        type: integer
        default: 50
      - in: query
        name: recordNumber
        type: string
        description: Application or Registration Number filter
      - in: query
        name: registrationStatus
        type: array
        items:
          type: string
          enum: [ACTIVE, EXPIRED, SUSPENDED, CANCELLED]
        description: Registration status filter
      - in: query
        name: registrationType
        type: array
        items:
          type: string
          enum: [HOST, PLATFORM, STRATA_HOTEL]
        description: Registration type filter
      - in: query
        name: sortBy
        type: string
        default: id
        description: Field to sort by (e.g., application_date, id, status)
      - in: query
        name: sortOrder
        type: string
        enum: [asc, desc]
        default: desc
        description: Sort order (ascending or descending)
    responses:
      200:
        description:
      401:
        description:
    """

    try:
        UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        account_id = request.headers.get("Account-Id", None)
        if not account_id:
            return error_response(HTTPStatus.BAD_REQUEST, "Account-Id header is required.")

        search_text = request.args.get("text", None)
        status_values = request.args.getlist("status")
        page = request.args.get("page", 1)
        limit = request.args.get("limit", 50)
        record_number = request.args.get("recordNumber", None)
        registration_statuses = request.args.getlist("registrationStatus")
        registration_types = request.args.getlist("registrationType")
        sort_by = request.args.get("sortBy", "id")
        sort_order = request.args.get("sortOrder", "desc")
        has_email_failure = _parse_optional_bool_arg("hasEmailFailure")
        if sort_by not in VALID_SORT_FIELDS:
            sort_by = "id"
        if sort_order not in ["asc", "desc"]:
            sort_order = "desc"
        if search_text and len(search_text) < 3:
            return error_response(HTTPStatus.BAD_REQUEST, "Search term must be at least 3 characters long.")

        filter_criteria = ApplicationSearch(
            statuses=status_values,
            page=int(page),
            limit=int(limit),
            search_text=search_text,
            record_number=record_number,
            registration_statuses=registration_statuses,
            registration_types=registration_types,
            sort_by=sort_by,
            sort_order=sort_order,
            account_id=int(account_id),
            has_email_failure=has_email_failure,
        )

        application_list = ApplicationService.search_applications(filter_criteria=filter_criteria)
        return jsonify(application_list), HTTPStatus.OK
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)
