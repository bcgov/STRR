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
# pylint: disable=too-many-lines

"""
This module provides a simple flask blueprint with a single 'home' route that returns a JSON response.
"""

import logging
import traceback
from http import HTTPStatus
from io import BytesIO

from flasgger import swag_from
from flask import Blueprint, current_app, g, jsonify, request, send_file
from flask_cors import cross_origin
from sqlalchemy import and_, or_
from werkzeug.utils import secure_filename

from strr_api.common.auth import jwt
from strr_api.enums.enum import (
    ApplicationType,
    ErrorMessage,
    RegistrationNocStatus,
    RegistrationStatus,
    RegistrationType,
    Role,
)
from strr_api.exceptions import (
    AuthException,
    ExternalServiceException,
    JurisdictionUpdateException,
    ValidationException,
    error_response,
    exception_response,
)
from strr_api.models import Application, Document, User
from strr_api.models.dataclass import RegistrationSearch
from strr_api.responses import Events
from strr_api.schemas.utils import validate
from strr_api.services import (
    DocumentService,
    EventsService,
    InteractionService,
    RegistrationService,
    SnapshotService,
    UserService,
)
from strr_api.services.application_service import RENEWAL_APPROVED_STATES, RENEWAL_FINISHED_STATES
from strr_api.services.examiner_note_service import ExaminerNoteNotAllowedException, ExaminerNoteService
from strr_api.services.registration_service import (
    REGISTRATION_STATES_STAFF_ACTION,
    REGISTRATION_STATES_STAFF_ASSIGNABLE,
)
from strr_api.utils.renewal_window import RenewalWindow
from strr_api.utils.user_context import UserContext
from strr_api.validators.DocumentUploadValidator import limit_document_upload_size, validate_document_upload

logger = logging.getLogger("api")
bp = Blueprint("registrations", __name__)

VALID_REGISTRATION_SORT_FIELDS = ["id", "registration_number", "start_date", "expiry_date", "status"]


def _parse_optional_bool_arg(param_name: str):
    """Parse an optional boolean query parameter ('true'/'false') or return None when omitted/empty."""
    raw_val = request.args.get(param_name, None)
    return raw_val.lower() == "true" if raw_val is not None and raw_val != "" else None


@bp.route("", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_registrations():
    """
    Get registrations for current user.
    ---
    tags:
      - registration
    parameters:
      - in: header
        name: Account-Id
        type: integer
        description: SBC Account Id.
      - in: query
        name: status
        enum: [ACTIVE, EXPIRED, SUSPENDED]
      - in: query
        name: registration_type
        enum: [HOST, PLATFORM, STRATA_HOTEL]
        description: Filter by registration type.
      - in: query
        name: sort_by
        enum: [ID, STATUS]
      - in: query
        name: sort_desc
        type: boolean
        description: false or omitted for ascending, true for descending order.
      - in: query
        name: offset
        type: integer
        default: 1
      - in: query
        name: limit
        type: integer
        default: 50
    responses:
      200:
        description:
      401:
        description:
    """
    account_id = request.headers.get("Account-Id")
    status = request.args.get("status", None)
    registration_type = request.args.get("registration_type", None)
    sort_by = request.args.get("sort_by", None)
    sort_desc: bool = request.args.get("sort_desc", "false").lower() == "true"
    offset: int = int(request.args.get("offset", 1))
    limit: int = int(request.args.get("limit", 50))
    has_email_failure = _parse_optional_bool_arg("hasEmailFailure")

    return (
        RegistrationService.list_registrations(
            account_id,
            status,
            registration_type,
            sort_by,
            sort_desc,
            offset,
            limit,
            has_email_failure=has_email_failure,
        ),
        HTTPStatus.OK,
    )


@bp.route("/<int:registration_id>", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_registration(registration_id):
    """
    Get registration by id
    ---
    tags:
      - registration
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: ID of the registration
    responses:
      200:
        description:
      401:
        description:
      404:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id")
        registration = RegistrationService.get_registration(account_id, registration_id)
        if not registration:
            return error_response(HTTPStatus.NOT_FOUND, "Registration not found")

        reg_dict = RegistrationService.serialize(registration)
        RegistrationService.enrich_document_added_on_from_gcp(reg_dict)
        return reg_dict, HTTPStatus.OK

    except AuthException as auth_exception:
        return exception_response(auth_exception)


@bp.route("/<int:registration_id>/snapshots/<int:snapshot_id>", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_registration_snapshot(registration_id, snapshot_id):
    """
    Get snapshot details for a registration.
    ---
    tags:
      - registration
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: ID of the registration
      - in: path
        name: snapshot_id
        type: integer
        required: true
        description: ID of the snapshot
    responses:
      200:
        description:
      401:
        description:
      404:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id")
        registration = RegistrationService.get_registration(account_id, registration_id)
        if not registration:
            return error_response(HTTPStatus.NOT_FOUND, ErrorMessage.REGISTRATION_NOT_FOUND.value)

        snapshot = SnapshotService.get_snapshot(registration.id, snapshot_id)
        if not snapshot:
            return error_response(HTTPStatus.NOT_FOUND, "Snapshot not found")

        return SnapshotService.serialize(snapshot), HTTPStatus.OK

    except AuthException as auth_exception:
        return exception_response(auth_exception)


@bp.route("/<registration_number>/validate", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def validate_registration(registration_number):
    """
    Returns whether a registration is valid or not.
    ---
    tags:
      - registration
    parameters:
      - in: path
        name: registration_number
        type: string
        required: true
        description: Registration Number
    responses:
      200:
        description:
      401:
        description:
    """

    try:
        return {"isValid": RegistrationService.is_registration_valid(registration_number)}, HTTPStatus.OK
    except Exception as exception:
        logger.error("Error in validating registration number: %s", repr(exception))
        return error_response(ErrorMessage.PROCESSING_ERROR.value, HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/documents/<file_key>", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_registration_file_by_id(registration_id, file_key):
    """
    Get registration file contents for given registration id and document id.
    ---
    tags:
      - registration
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: ID of the registration
      - in: path
        name: file_key
        type: string
        required: true
        description: File key from the upload document response
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
      404:
        description:
      502:
        description:
    """

    try:
        # only allow download for registrations that belong to the user
        account_id = request.headers.get("Account-Id")
        registration = RegistrationService.get_registration(account_id, registration_id)
        if not registration:
            raise AuthException()

        document = DocumentService.get_registration_document_by_key(registration_id, file_key)
        if not document:
            return error_response(HTTPStatus.NOT_FOUND, "Document not found")
        file_content = DocumentService.get_file_by_key(file_key)
        return send_file(
            BytesIO(file_content), as_attachment=True, download_name=document.file_name, mimetype=document.file_type
        )
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)


@bp.route("/<int:registration_id>/documents", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@limit_document_upload_size
def upload_registration_document(registration_id):
    """
    Upload a document for a registration.
    ---
    tags:
      - registration
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration ID
      - name: file
        in: formData
        type: file
        required: true
        description: The file to upload
      - name: documentType
        in: formData
        type: string
        required: false
        description: Type of document being uploaded
      - name: isUploadedFromAffectedMunicipality
        in: formData
        type: boolean
        required: false
        description: Whether the document was uploaded from an affected municipality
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
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if not user:
            raise AuthException()

        account_id = request.headers.get("Account-Id")
        registration = RegistrationService.get_registration(account_id, registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)

        noc_status = registration.noc_status
        document_type = request.form.get("documentType", "OTHERS")
        if not UserService.is_strr_staff_or_system():
            is_bl_upload = document_type == Document.DocumentType.LOCAL_GOVT_BUSINESS_LICENSE.name
            is_uploaded_from_affected_municipality = (
                request.form.get("isUploadedFromAffectedMunicipality", "false").lower() == "true"
            )
            is_active_registration = registration.status == RegistrationStatus.ACTIVE

            # Override NOC check for business license uploads
            if is_bl_upload and is_uploaded_from_affected_municipality and is_active_registration:
                logger.info("Allowing business license upload for registration %s", registration.id)
            elif noc_status not in (RegistrationNocStatus.NOC_PENDING, RegistrationNocStatus.NOC_EXPIRED):
                logger.error("Registration %s has invalid NOC status %s", registration.id, noc_status)
                return error_response(
                    message=ErrorMessage.REGISTRATION_DOCUMENT_UPLOAD_NOC_STATUS.value,
                    http_status=HTTPStatus.BAD_REQUEST,
                )

        file = validate_document_upload(request.files)
        filename = secure_filename(file.filename)

        document_response = DocumentService.upload_document(
            filename,
            file.content_type,
            file.read(),
            metadata={
                "upload_source": "registration",
                "entity_id": registration.id,
                "registration_number": registration.registration_number,
                "document_type": document_type,
                "upload_step": "registration_document",
            },
        )

        registration = RegistrationService.upload_document_to_registration(
            registration=registration,
            file_name=filename,
            file_type=file.content_type,
            file_key=document_response["fileKey"],
            document_type=document_type,
            user=user,
        )
        return RegistrationService.serialize(registration), HTTPStatus.CREATED

    except AuthException as auth_exception:
        logger.error("AuthException in upload_registration_document: %s", repr(auth_exception))
        logging.error("Traceback: %s", traceback.format_exc())
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)
    except ValidationException as validation_exception:
        logger.warning("ValidationException in upload_registration_document: %s", repr(validation_exception))
        logger.warning("Traceback: %s", traceback.format_exc())
        return exception_response(validation_exception)
    except ExternalServiceException as service_exception:
        logger.error("ExternalServiceException in upload_registration_document: %s", repr(service_exception))
        logging.error("Traceback: %s", traceback.format_exc())
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/events", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_registration_events(registration_id):
    """
    Get events for given registration id.
    ---
    tags:
      - registration
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: ID of the registration
    responses:
      200:
        description:
      401:
        description:
      403:
        description:
    """

    try:
        account_id = request.headers.get("Account-Id")
        user = User.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        include_interaction_delivery = request.args.get("include_interaction_delivery", "false").lower() == "true"
        if not user:
            raise AuthException()

        only_show_visible_to_user = not UserService.is_strr_staff_or_system()
        registration = RegistrationService.get_registration(account_id, registration_id)
        if not registration:
            raise AuthException()

        records = EventsService.fetch_registration_events(registration_id, only_show_visible_to_user)
        response_events = [Events.from_db(record).model_dump(mode="json") for record in records]
        if include_interaction_delivery:
            response_events.extend(InteractionService.filing_history_rows_for_registration(registration_id))
            response_events.sort(key=lambda event: event.get("createdDate") or "")
        return (
            jsonify(response_events),
            HTTPStatus.OK,
        )
    except AuthException as auth_exception:
        return exception_response(auth_exception)


@bp.route("/<int:registration_id>/notes", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def get_registration_notes(registration_id):
    """
    List examiner notes for a registration (staff only).
    ---
    tags:
      - registration
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration ID
    responses:
      200:
        description: registrationId, truncated, notes (registration-owned only, max 500)
      401:
        description:
      403:
        description: Not STRR staff
      404:
        description: Registration not found
    """
    try:
        registration = RegistrationService.get_registration(None, registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)
        notes, truncated = ExaminerNoteService.list_by_registration_id(registration_id)
        logger.info(
            "Listed %d examiner notes for registration_id=%s (number=%s), truncated=%s",
            len(notes),
            registration.id,
            registration.registration_number,
            truncated,
        )
        return (
            jsonify(ExaminerNoteService.build_registration_list_response(registration, notes, truncated)),
            HTTPStatus.OK,
        )
    except Exception as exception:
        logger.exception(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/notes", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def create_registration_note(registration_id):
    """
    Create an examiner note on a registration (staff only).
    ---
    tags:
      - registration
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration ID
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
        description: Registration not found
    """
    try:
        user = User.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if not user:
            raise AuthException()
        registration = RegistrationService.get_registration(None, registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)
        json_input = request.get_json(silent=True) or {}
        note = ExaminerNoteService.create_registration_note(registration, user, json_input.get("text"))
        current_app.logger.info(
            "Created examiner note id=%s for registration_id=%s (number=%s) by user=%s",
            note.id,
            registration.id,
            registration.registration_number,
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


@bp.route("/<int:registration_id>/status", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_CANCEL_REGISTRATION.value, Role.STRR_EXAMINER.value, Role.SYSTEM.value])
def update_registration_status(registration_id):
    """
    Update registration status.
    ---
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration Id
    responses:
      200:
        description:
      401:
        description:
      404:
        description:
    """

    try:
        reviewer = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        json_input = request.get_json()
        status = json_input.get("status")
        if not status or status not in REGISTRATION_STATES_STAFF_ACTION:
            return error_response(
                http_status=HTTPStatus.BAD_REQUEST, message=ErrorMessage.REGISTRATION_STATUS_UPDATE_NOT_ALLOWED.value
            )

        registration = RegistrationService.get_registration_by_id(registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)

        # Validate that the current user is the assignee
        if not RegistrationService.validate_user_is_assignee(reviewer, registration):
            return error_response(
                message="Only the assigned examiner can perform this action",
                http_status=HTTPStatus.FORBIDDEN,
            )

        registration = RegistrationService.update_registration_status(
            registration=registration, json_input=json_input, reviewer=reviewer
        )
        return RegistrationService.serialize(registration), HTTPStatus.OK
    except Exception as exception:
        logger.error(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/todos", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def get_todos(registration_id):
    """
    Get todos for a registration.
    ---
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration Id
    responses:
      200:
        description: Success
      401:
        description: Unauthorized to retrieve the todos for the registration.
      500:
        description: Unexpected error during processing.
    """
    try:
        account_id = request.headers.get("Account-Id")
        user = User.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if not user:
            raise AuthException()
        registration = RegistrationService.get_registration(account_id, registration_id)
        if not registration:
            raise AuthException()

        todos = []
        renewal_window = RenewalWindow.for_registration(registration)

        if registration.noc_status == RegistrationNocStatus.NOC_PENDING:
            todos.append({"task": {"type": "NOC_PENDING"}})

        if registration.status in [RegistrationStatus.ACTIVE, RegistrationStatus.EXPIRED]:
            if renewal_window.is_open:
                renewal_application = (
                    Application.query.filter(
                        Application.registration_id == registration.id,
                        Application.type == ApplicationType.RENEWAL.value,
                        Application.status.in_([Application.Status.PAYMENT_DUE.value, Application.Status.DRAFT.value]),
                    )
                    .order_by(
                        (Application.status == Application.Status.PAYMENT_DUE.value).desc(),
                        Application.application_date.desc(),
                    )
                    .first()
                )

                if renewal_application:
                    is_payment_due = renewal_application.status == Application.Status.PAYMENT_DUE.value
                    todo_type = (
                        "REGISTRATION_RENEWAL_PAYMENT_PENDING" if is_payment_due else "REGISTRATION_RENEWAL_DRAFT"
                    )
                    todos.append({"task": {"type": todo_type, "detail": renewal_application.application_number}})
                else:
                    # Renew is hidden while a submitted renewal is still in progress, whenever it was submitted, as
                    # create_application's 409 check refuses a new renewal then. It's also hidden once a renewal
                    # submitted in this window is approved, provisionally or in full; an approval from an earlier
                    # window doesn't count. A declined renewal never counts, so the host can renew again.
                    finished_statuses = [status.value for status in RENEWAL_FINISHED_STATES]
                    approved_statuses = [status.value for status in RENEWAL_APPROVED_STATES]
                    submitted_renewal_application = (
                        Application.query.filter(
                            Application.registration_id == registration.id,
                            Application.type == ApplicationType.RENEWAL.value,
                            or_(
                                Application.status.notin_(
                                    [
                                        Application.Status.DRAFT.value,
                                        Application.Status.PAYMENT_DUE.value,
                                        *finished_statuses,
                                    ]
                                ),
                                and_(
                                    Application.status.in_(approved_statuses),
                                    Application.application_date >= renewal_window.start_utc,
                                ),
                            ),
                        )
                        .order_by(Application.application_date.desc())
                        .first()
                    )

                    if not submitted_renewal_application:
                        todos.append({"task": {"type": "REGISTRATION_RENEWAL"}})

        return {
            "todos": todos,
            "renewalWindow": {
                "startDate": renewal_window.start_date.isoformat(),
                "hasStarted": not renewal_window.is_not_yet_open,
            },
        }, HTTPStatus.OK
    except AuthException as auth_exception:
        return exception_response(auth_exception)
    except Exception as exception:
        logger.error(exception)
        logging.error("Traceback: %s", traceback.format_exc())
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/str-address", methods=("PATCH",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def update_registration_unit_address(registration_id):
    """Update the rental unit address for a host registration."""
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        json_input = request.get_json()

        [valid, errors] = validate(json_input, "host_update_address")
        if not valid:
            return error_response(message="Invalid request", http_status=HTTPStatus.BAD_REQUEST, errors=errors)

        unit_address = json_input.get("unitAddress")
        registration = RegistrationService.get_registration_by_id(registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)
        if registration.registration_type != RegistrationType.HOST.value or registration.status not in (
            RegistrationStatus.ACTIVE,
            RegistrationStatus.EXPIRED,
        ):
            return error_response(
                message="Unit address update is only allowed for active or expired Host type registrations",
                http_status=HTTPStatus.BAD_REQUEST,
            )
        registration = RegistrationService.update_host_unit_address(registration, unit_address, user)
        return jsonify(RegistrationService.serialize(registration)), HTTPStatus.OK
    except JurisdictionUpdateException as exception:
        logger.error(exception)
        return error_response(message=exception.message, http_status=exception.status_code)
    except Exception as exception:
        logger.error(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>", methods=("PATCH",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def update_registration(registration_id):
    """Update registration details (currently supports email only)."""
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        json_input = request.get_json()

        [valid, errors] = validate(json_input, "registration_update")
        if not valid:
            return error_response(message="Invalid request", http_status=HTTPStatus.BAD_REQUEST, errors=errors)

        # Get registration - validate ownership or staff role
        is_staff = UserService.is_strr_staff_or_system()
        if is_staff:
            registration = RegistrationService.get_registration_by_id(registration_id)
        else:
            account_id = request.headers.get("Account-Id")
            registration = RegistrationService.get_registration(account_id, registration_id)

        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)

        if registration.registration_type != RegistrationType.HOST.value:
            return error_response(
                message="Registration update is only allowed for Host type registrations",
                http_status=HTTPStatus.BAD_REQUEST,
            )

        # Update registration
        registration = RegistrationService.update_registration(registration, json_input, user)
        return jsonify(RegistrationService.serialize(registration)), HTTPStatus.OK
    except Exception as exception:
        logger.exception(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


# TODO: Certificates are not supported for the MVP release. This functionality will be supported in a future release.
# @bp.route("/<registration_id>/certificate", methods=("POST",))
# @swag_from({"security": [{"Bearer": []}]})
# @cross_origin(origin="*")
# @jwt.requires_auth
# @jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.SYSTEM.value])
# def issue_registration_certificate(registration_id):
#     try:
#         registration = RegistrationService.get_registration(g.jwt_oidc_token_info, registration_id)
#         if not registration:
#             return error_response(HTTPStatus.NOT_FOUND, ErrorMessage.REGISTRATION_NOT_FOUND.value)
#         if registration.registration_type == RegistrationType.PLATFORM.value:
#             return error_response(
#                 message=ErrorMessage.PLATFORM_ISSUE_CERTIFICATE_ERROR.value,
#                 http_status=HTTPStatus.BAD_REQUEST,
#             )
#
#         RegistrationService.generate_registration_certificate(registration)
#         return RegistrationService.serialize(registration), HTTPStatus.CREATED
#     except AuthException as auth_exception:
#         return exception_response(auth_exception)
#
#
# @bp.route("/<registration_id>/certificate", methods=("GET",))
# @swag_from({"security": [{"Bearer": []}]})
# @cross_origin(origin="*")
# @jwt.requires_auth
# def get_registration_certificate(registration_id):
#     try:
#         account_id = request.headers.get("Account-Id")
#         registration = RegistrationService.get_registration(account_id, registration_id)
#         if not registration:
#             raise AuthException()
#
#         certificate = RegistrationService.get_latest_certificate(registration)
#         if not certificate:
#             return error_response(HTTPStatus.NOT_FOUND, "Certificate not found")
#
#         return send_file(
#             BytesIO(certificate.certificate),
#             as_attachment=True,
#             download_name="Host Registration Certificate.pdf",
#             mimetype=ContentType.PDF.value,
#         )
#     except AuthException as auth_exception:
#         return exception_response(auth_exception)


@bp.route("/permit-validation-registration", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.SYSTEM.value])
def create_registration_for_permit_validation():
    """
    Create minimum registration for permit validation.
    """
    try:
        json_input = request.get_json()
        registrations = json_input.get("registrations")
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        for registration in registrations:
            RegistrationService.create_registration_for_permit_validation(registration, user.id)
        return {}, HTTPStatus.OK
    except Exception as exception:
        logger.error(exception)
        logging.error("Traceback: %s", traceback.format_exc())
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<registration_number>/expiry", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_TESTER.value])
def update_expiry_date_for_registration(registration_number):
    """
    Update start date, end date and status of a registration.
    """
    try:
        json_input = request.get_json()
        expiry_date_str = json_input.get("expiryDate")
        UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        registration = RegistrationService.find_by_registration_number(registration_number)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)
        RegistrationService.update_registration_dates(registration=registration, expiry_date=expiry_date_str)
        return jsonify(RegistrationService.serialize(registration)), HTTPStatus.OK
    except Exception as exception:
        logger.error(exception)
        logging.error("Traceback: %s", traceback.format_exc())
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/decision/set-aside", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def set_aside_decision(registration_id):
    """
    Set aside a registration.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration ID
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
        registration = RegistrationService.get_registration_by_id(registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)
        if not RegistrationService.validate_user_is_assignee(user, registration):
            return error_response(
                message="Only the assigned examiner can set aside the registration",
                http_status=HTTPStatus.FORBIDDEN,
            )
        registration = RegistrationService.set_aside_decision(registration, user)
        return jsonify(RegistrationService.serialize(registration)), HTTPStatus.OK
    except Exception as exception:
        logger.error(exception)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/notice-of-consideration", methods=("POST",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def send_notice_of_consideration(registration_id):
    """
    Send a Notice of consideration for the specified registration.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration ID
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
        reviewer = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        json_input = request.get_json()
        content = json_input.get("content", "").strip()
        if not content:
            return error_response(
                message="NOC content is required",
                http_status=HTTPStatus.BAD_REQUEST,
            )
        registration = RegistrationService.get_registration_by_id(registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)
        if registration.status != RegistrationStatus.ACTIVE:
            return error_response(
                message="Registration should be active to send NOC",
                http_status=HTTPStatus.BAD_REQUEST,
            )

        if not RegistrationService.validate_user_is_assignee(reviewer, registration):
            return error_response(
                message="Only the assigned examiner can send notice of consideration",
                http_status=HTTPStatus.FORBIDDEN,
            )

        registration = RegistrationService.send_notice_of_consideration(registration, content, reviewer)
        return jsonify(RegistrationService.serialize(registration)), HTTPStatus.OK
    except Exception as exception:
        logger.error(exception)
        logging.error("Traceback: %s", traceback.format_exc())
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/assign", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def assign_registration(registration_id):
    """
    Update the assignee of a registration.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration ID
    responses:
      200:
        description:
      401:
        description:
      404:
        description:
      400:
        description:
    """
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if not user:
            raise AuthException()

        registration = RegistrationService.get_registration_by_id(registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)
        if registration.status.value not in REGISTRATION_STATES_STAFF_ASSIGNABLE:
            return error_response(
                message="Registration status does not allow assignment",
                http_status=HTTPStatus.BAD_REQUEST,
            )

        registration = RegistrationService.assign_registration(registration, user.id)
        return jsonify(RegistrationService.serialize(registration)), HTTPStatus.OK
    except Exception:
        logger.error("Error assigning registration assignee: ", exc_info=True)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/<int:registration_id>/unassign", methods=("PUT",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def unassign_registration(registration_id):
    """
    Unassign the assignee from a registration.
    ---
    tags:
      - examiner
    parameters:
      - in: path
        name: registration_id
        type: integer
        required: true
        description: Registration ID
    responses:
      200:
        description:
      401:
        description:
      404:
        description:
      400:
        description:
    """
    try:
        user = UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)
        if not user:
            raise AuthException()

        registration = RegistrationService.get_registration_by_id(registration_id)
        if not registration:
            return error_response(http_status=HTTPStatus.NOT_FOUND, message=ErrorMessage.REGISTRATION_NOT_FOUND.value)
        if registration.status.value not in REGISTRATION_STATES_STAFF_ASSIGNABLE:
            return error_response(
                message="Registration status does not allow assignment changes",
                http_status=HTTPStatus.BAD_REQUEST,
            )
        if not registration.reviewer_id:
            return error_response(
                message="Registration is not assigned to any user",
                http_status=HTTPStatus.BAD_REQUEST,
            )

        registration = RegistrationService.unassign_registration(registration, user.id)
        return jsonify(RegistrationService.serialize(registration)), HTTPStatus.OK
    except Exception:
        logger.error("Error unassigning registration assignee: ", exc_info=True)
        return error_response(message=ErrorMessage.PROCESSING_ERROR.value, http_status=HTTPStatus.INTERNAL_SERVER_ERROR)


@bp.route("/search", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
@jwt.has_one_of_roles([Role.STRR_EXAMINER.value, Role.STRR_INVESTIGATOR.value])
def search_registrations():
    """
    Search Registrations.
    ---
    tags:
      - examiner
    parameters:
      - in: query
        name: status
        type: array
        items:
          type: string
          enum: [ACTIVE, EXPIRED, SUSPENDED, CANCELLED]
        description: Registration Status Filter.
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
        description: Registration Number filter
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
        description: Field to sort by (e.g., start_date, id, status)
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
        description: Requirement filter (e.g., PR, BL, PROHIBITED, NO_REQ, PR_EXEMPT_STRATA_HOTEL, PR_EXEMPT_FARM_LAND, PR_EXEMPT_FRACTIONAL_OWNERSHIP, PLATFORM_MAJOR, PLATFORM_MEDIUM, PLATFORM_MINOR, STRATA_PR, STRATA_NO_PR). Can provide multiple values.
      - in: query
        name: approvalMethod
        type: array
        items:
          type: string
          enum: [FULL_REVIEW_APPROVED, AUTO_APPROVED, PROVISIONALLY_APPROVED]
        description: Approval method filter, on the latest application's status. Can provide multiple values. Registrations that reviewRenew would match are left out of the approved results (FULL_REVIEW_APPROVED, AUTO_APPROVED, and provisional with an examiner decision), and provisional records with no examiner decision are only returned when no renewal has been filed.
      - in: query
        name: examinerReviewed
        type: boolean
        description: When provided with approvalMethod, filter provisional records by whether an examiner decision exists at either registration level or latest application level. When omitted, provisional records of either kind are returned.
      - in: query
        name: nocStatus
        type: array
        items:
          type: string
          enum: [NOC_EXPIRED, NOC_PENDING]
        description: NOC status filter. Can provide multiple values.
      - in: query
        name: isSetAside
        type: boolean
        description: Filter for set aside registrations when true.
      - in: query
        name: localGov
        type: string
        description: Local government (jurisdiction) filter
      - in: query
        name: reviewRenew
        type: boolean
        description: When true, only return registrations with no registration-level decider and at least one renewal in PROVISIONALLY_APPROVED/PROVISIONAL_REVIEW with no decider, whatever applications came after it.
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
        registration_types = request.args.getlist("registrationType")
        sort_by = request.args.get("sortBy", "id")
        sort_order = request.args.get("sortOrder", "desc")
        assignee = request.args.get("assignee", None)
        requirements = request.args.getlist("requirement") or None
        approval_methods = request.args.getlist("approvalMethod") or None
        examiner_reviewed_param = request.args.get("examinerReviewed", None)
        examiner_reviewed = examiner_reviewed_param.lower() == "true" if examiner_reviewed_param else None
        noc_statuses = request.args.getlist("nocStatus") or None
        is_set_aside_param = request.args.get("isSetAside", None)
        is_set_aside = is_set_aside_param.lower() == "true" if is_set_aside_param else None
        local_gov = request.args.get("localGov", None) or None
        review_renew_param = request.args.get("reviewRenew", None)
        review_renew = review_renew_param.lower() == "true" if review_renew_param else None
        has_email_failure = _parse_optional_bool_arg("hasEmailFailure")
        if sort_by not in VALID_REGISTRATION_SORT_FIELDS:
            sort_by = "id"
        if sort_order not in ["asc", "desc"]:
            sort_order = "desc"
        if search_text and len(search_text) < 3:
            return error_response(HTTPStatus.BAD_REQUEST, "Search term must be at least 3 characters long.")

        filter_criteria = RegistrationSearch(
            statuses=status_values,
            page=int(page),
            limit=int(limit),
            search_text=search_text,
            record_number=record_number,
            registration_types=registration_types,
            sort_by=sort_by,
            sort_order=sort_order,
            assignee=assignee,
            requirements=requirements,
            approval_methods=approval_methods,
            examiner_reviewed=examiner_reviewed,
            noc_statuses=noc_statuses,
            is_set_aside=is_set_aside,
            local_gov=local_gov,
            review_renew=review_renew,
            has_email_failure=has_email_failure,
        )

        registration_list = RegistrationService.search_registrations(filter_criteria=filter_criteria)
        return jsonify(registration_list), HTTPStatus.OK
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)


@bp.route("/user/search", methods=("GET",))
@swag_from({"security": [{"Bearer": []}]})
@cross_origin(origin="*")
@jwt.requires_auth
def user_search_registrations():
    """
    Search Registrations for current user.
    ---
    tags:
      - registration
    parameters:
      - in: query
        name: status
        type: array
        items:
          type: string
          enum: [ACTIVE, EXPIRED, SUSPENDED, CANCELLED]
        description: Registration Status Filter.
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
        description: Registration Number filter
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
        description: Field to sort by (e.g., start_date, id, status)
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
        registration_types = request.args.getlist("registrationType")
        sort_by = request.args.get("sortBy", "id")
        sort_order = request.args.get("sortOrder", "desc")
        has_email_failure = _parse_optional_bool_arg("hasEmailFailure")
        if sort_by not in VALID_REGISTRATION_SORT_FIELDS:
            sort_by = "id"
        if sort_order not in ["asc", "desc"]:
            sort_order = "desc"
        if search_text and len(search_text) < 3:
            return error_response(HTTPStatus.BAD_REQUEST, "Search term must be at least 3 characters long.")

        filter_criteria = RegistrationSearch(
            statuses=status_values,
            page=int(page),
            limit=int(limit),
            search_text=search_text,
            record_number=record_number,
            registration_types=registration_types,
            sort_by=sort_by,
            sort_order=sort_order,
            account_id=int(account_id),
            has_email_failure=has_email_failure,
        )

        registration_list = RegistrationService.search_registrations(filter_criteria=filter_criteria)
        return jsonify(registration_list), HTTPStatus.OK
    except ExternalServiceException as external_exception:
        return exception_response(external_exception)


def _parse_query_json_body():
    """Parse optional JSON object body, treating empty bodies as {} and non-JSON text as 400."""
    raw_json = request.get_json(silent=True)
    if raw_json is not None:
        return raw_json
    if request.get_data(as_text=True).strip():
        raise ValidationException("Invalid JSON request payload.")
    return {}


def _authorize_registration_query_mode(request_json, can_read: bool, can_export: bool):
    """Return a 403 error response if caller lacks the capability for the requested query mode."""
    if not isinstance(request_json, dict):
        return None
    if request_json.get("registrationNumbers") is not None and not can_read:
        return error_response(
            http_status=HTTPStatus.FORBIDDEN,
            message="Targeted registration lookup requires 'strr.registrations:read' capability.",
        )
    if not can_export and request_json.get("registrationNumbers") is None:
        return error_response(
            http_status=HTTPStatus.FORBIDDEN,
            message="Full synchronization feed requires 'strr.registrations:export' capability. "
            "Provide 'registrationNumbers' for targeted lookup.",
        )
    return None


@bp.route("/:query", methods=("POST", "QUERY"))
@bp.route("/query", methods=("POST", "QUERY"))
@cross_origin(origin="*")
@jwt.requires_auth
def query_registrations():
    """
    Query registration snapshots.
    Supports incremental CDC synchronization for authorized callers (registration.export capability),
    and targeted batch lookups with capability-based PII masking (registration.pii capability).
    ---
    tags:
      - registrations
    parameters:
      - in: body
        name: body
        schema:
          type: object
    responses:
      200:
        description: List of registration snapshots with nextCursor.
      400:
        description: Invalid request parameters or cursor token.
      401:
        description: Authentication required.
      403:
        description: Full CDC export forbidden without registration.export capability.
    """
    try:
        user_context = UserContext()
        can_export = user_context.can_export_registrations()
        can_read_pii = user_context.can_read_registration_pii()
        can_read = user_context.can_read_registrations()

        if not can_read and not can_export:
            return error_response(
                http_status=HTTPStatus.FORBIDDEN,
                message="Registration query requires 'strr.registrations:read' or 'strr.registrations:export' capability.",
            )

        request_json = _parse_query_json_body()
        if auth_error := _authorize_registration_query_mode(request_json, can_read, can_export):
            return auth_error

        valid, schema_errors = validate(request_json, "registration_query")
        if not valid:
            return error_response(
                http_status=HTTPStatus.BAD_REQUEST,
                message="Invalid request payload structure.",
                errors=schema_errors,
            )

        response_data = RegistrationService.execute_query(
            payload=request_json,
            can_export=can_export,
            can_read_pii=can_read_pii,
            can_read=can_read,
        )

        UserService.get_or_create_user_by_jwt(g.jwt_oidc_token_info)

        return jsonify(response_data), HTTPStatus.OK

    except ValidationException as ve:
        logger.warning("Registration query validation error: %s", ve)
        return error_response(
            http_status=HTTPStatus.BAD_REQUEST,
            message=str(ve),
        )
    except AuthException as auth_err:
        return exception_response(auth_err)
    except ExternalServiceException as ext_err:
        return exception_response(ext_err)
    except Exception as e:
        logger.exception("Unhandled error in registration query: %s", e)
        return error_response(
            http_status=HTTPStatus.INTERNAL_SERVER_ERROR,
            message="An internal error occurred while querying registrations.",
        )
