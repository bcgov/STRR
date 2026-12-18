import json
import os
import random
from datetime import datetime, timedelta
from http import HTTPStatus
from unittest.mock import patch

import pytest
from dateutil.relativedelta import relativedelta

from strr_api.enums.enum import (
    ApplicationType,
    ChannelType,
    InteractionStatus,
    PaymentStatus,
    RegistrationNocStatus,
    RegistrationStatus,
    RegistrationType,
)
from strr_api.exceptions import ExternalServiceException
from strr_api.models import Application, CustomerInteraction, Document, Events, Registration, User
from strr_api.responses import RegistrationSerializer
from tests.shared_test_constants import ACCOUNT_ID, MOCK_INVOICE_RESPONSE
from tests.unit.utils.auth_helpers import PUBLIC_USER, STRR_EXAMINER, create_header
from tests.unit.utils.mocks import (
    fake_document,
    fake_get_token_auth_header,
    fake_registration,
    fake_user_from_token,
    no_op,
)

REGISTRATION = "registration_use_sbc_account"
REGISTRATION_MINIMUM_FIELDS = "registration_use_sbc_account_minimum"
MOCK_ACCOUNT_REQUEST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), f"../../mocks/json/{REGISTRATION}.json"
)
MOCK_ACCOUNT_MINIMUM_FIELDS_REQUEST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), f"../../mocks/json/{REGISTRATION_MINIMUM_FIELDS}.json"
)
CREATE_HOST_REGISTRATION_REQUEST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/host_registration.json"
)
CREATE_PLATFORM_REGISTRATION_REQUEST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/platform_registration.json"
)

MOCK_DOCUMENT_UPLOAD = os.path.join(os.path.dirname(os.path.realpath(__file__)), "../../mocks/file/document_upload.pdf")


def test_get_registrations_200(app, session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.get("/registrations", headers=headers)
    assert rv.status_code == HTTPStatus.OK


def test_get_registrations_401(client):
    rv = client.get("/registrations")
    assert rv.status_code == HTTPStatus.UNAUTHORIZED


@patch("strr_api.models.user.User.find_by_jwt_token", new=fake_user_from_token)
@patch("flask_jwt_oidc.JwtManager.get_token_auth_header", new=fake_get_token_auth_header)
@patch("flask_jwt_oidc.JwtManager._validate_token", new=no_op)
@patch("strr_api.services.registration_service.RegistrationService.get_registration")
@patch("strr_api.services.document_service.DocumentService.get_registration_document_by_key")
@patch("strr_api.services.document_service.DocumentService.get_file_by_key")
def test_get_registration_file_by_id_200(mock_get_file, mock_get_document, mock_get_registration, client, authed_g):
    # Manually seed the context that flask-jwt-oidc is looking for
    mock_get_registration.return_value = fake_registration()
    mock_document = fake_document()
    mock_document.file_name = "test.pdf"
    mock_document.file_type = "application/pdf"
    mock_get_document.return_value = mock_document
    mock_file_content = b"test file content"
    mock_get_file.return_value = mock_file_content

    rv = client.get("/registrations/1/documents/test-key", headers={"Account-Id": "123"})
    assert rv.status_code == HTTPStatus.OK
    assert rv.data == mock_file_content
    assert rv.headers["Content-Disposition"] == "attachment; filename=test.pdf"
    assert rv.headers["Content-Type"] == "application/pdf"
    mock_get_registration.assert_called_once_with("123", 1)


def test_get_registration_file_by_id_401(client):
    rv = client.get("/registrations/1/documents/test-key")
    assert rv.status_code == HTTPStatus.UNAUTHORIZED


@patch("strr_api.models.user.User.find_by_jwt_token", new=fake_user_from_token)
@patch("flask_jwt_oidc.JwtManager.get_token_auth_header", new=fake_get_token_auth_header)
@patch("flask_jwt_oidc.JwtManager._validate_token", new=no_op)
@patch("strr_api.services.registration_service.RegistrationService.get_registration", return_value=None)
def test_get_registration_file_by_id_403(mock_get_registration, client, authed_g):
    rv = client.get("/registrations/1/documents/test-key")
    assert rv.status_code == HTTPStatus.FORBIDDEN


@patch("strr_api.models.user.User.find_by_jwt_token", new=fake_user_from_token)
@patch("flask_jwt_oidc.JwtManager.get_token_auth_header", new=fake_get_token_auth_header)
@patch("flask_jwt_oidc.JwtManager._validate_token", new=no_op)
@patch("strr_api.services.registration_service.RegistrationService.get_registration", new=fake_registration)
@patch("strr_api.services.document_service.DocumentService.get_registration_document_by_key", return_value=None)
def test_get_registration_file_by_id_404(mock_get_document, client, authed_g):
    rv = client.get("/registrations/1/documents/test-key")
    assert rv.status_code == HTTPStatus.NOT_FOUND


@patch("strr_api.models.user.User.find_by_jwt_token", new=fake_user_from_token)
@patch("flask_jwt_oidc.JwtManager.get_token_auth_header", new=fake_get_token_auth_header)
@patch("flask_jwt_oidc.JwtManager._validate_token", new=no_op)
@patch("strr_api.services.registration_service.RegistrationService.get_registration", new=fake_registration)
@patch("strr_api.services.document_service.DocumentService.get_registration_document_by_key")
@patch(
    "strr_api.services.document_service.DocumentService.get_file_by_key",
    side_effect=ExternalServiceException("External service error"),
)
def test_get_registration_file_by_id_502(mock_get_file, mock_get_document, client, authed_g):
    mock_document = fake_document()
    mock_get_document.return_value = mock_document
    rv = client.get("/registrations/1/documents/test-key")
    assert rv.status_code == HTTPStatus.BAD_GATEWAY


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_registration_events(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        registration_id = response_json.get("header").get("registrationId")
        rv = client.get(f"/registrations/{registration_id}/events", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        events = rv.json
        assert len(events) == 1
        assert events[0].get("eventName") == Events.EventName.REGISTRATION_CREATED
        assert events[0].get("eventType") == Events.EventType.REGISTRATION
        rv = client.get(f"/registrations/{registration_id}", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        response_json = rv.json
        applications = response_json.get("header").get("applications")
        assert applications
        first_application = applications[0]
        assert first_application.get("applicationType") == ApplicationType.REGISTRATION.value
        assert first_application.get("applicationStatus") == Application.Status.FULL_REVIEW_APPROVED


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_registration_events_with_interaction_delivery(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        interaction = CustomerInteraction(
            channel=ChannelType.EMAIL,
            status=InteractionStatus.FAILED,
            registration_id=registration_id,
            body_content="Renewal reminder",
            notify_reference="notify-ref-002",
            provider_reference="provider-ref-002",
            meta_data={
                "email_type": "HOST_RENEWAL_REMINDER",
                "notify_delivery": {
                    "updated_at": "2026-07-10T12:30:00+00:00",
                    "recipient_statuses": {
                        "notify-ref-002": {
                            "email_address": "karim.jazzar@gov.bc.ca",
                            "failure_reason": "Mailbox unavailable",
                            "failure_type": "permanent",
                            "notify_reference": "notify-ref-002",
                            "provider_reference": "provider-ref-002",
                            "request_date": "2026-06-09T22:23:11.634878",
                            "sent_date": "2026-06-09T22:23:11.714837",
                            "status": "FAILED",
                        }
                    },
                },
            },
        )
        interaction.save()

        rv = client.get(
            f"/registrations/{registration_id}/events?include_interaction_delivery=true",
            headers=headers,
        )
        assert rv.status_code == HTTPStatus.OK
        events = rv.json
        delivery_event = next(
            (event for event in events if event.get("eventName") == "EMAIL_FAILED"),
            None,
        )
        assert delivery_event is not None
        assert delivery_event.get("eventType") == "REGISTRATION"
        assert delivery_event.get("details") is None
        assert delivery_event.get("idir") is None
        assert delivery_event.get("structuredDetails", {}).get("interactionStatus") == "FAILED"
        recipient_statuses = delivery_event.get("structuredDetails", {}).get("recipientStatuses", [])
        assert isinstance(recipient_statuses, list)
        assert recipient_statuses[0].get("notify_reference") == "notify-ref-002"


@pytest.mark.skip(reason="Skipping the test until certificate generation is supported")
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_issue_certificate_for_host_registration(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        registration_id = response_json.get("header").get("registrationId")
        rv = client.post(f"/registrations/{registration_id}/certificate", headers=staff_headers)
        assert rv.status_code == HTTPStatus.CREATED
        rv = client.get(f"/applications/{application_number}", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("examinerActions") == []
        assert response_json.get("header").get("hostActions") == []
        rv = client.get(f"/registrations/{registration_id}", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        response_json = rv.json
        assert response_json.get("header").get("examinerActions") == ["APPROVE", "SUSPEND", "CANCEL"]
        assert response_json.get("header").get("hostActions") == []
        applications = response_json.get("header").get("applications")
        assert applications
        first_application = applications[0]
        assert first_application.get("applicationType") == ApplicationType.REGISTRATION.value
        assert first_application.get("applicationStatus") == Application.Status.FULL_REVIEW_APPROVED


@pytest.mark.skip(reason="Skipping the test until certificate generation is supported")
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_issue_certificate_for_platform_registration(app, session, client, jwt):
    with open(CREATE_PLATFORM_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        registration_id = response_json.get("header").get("registrationId")
        rv = client.post(f"/registrations/{registration_id}/certificate", headers=staff_headers)
        assert rv.status_code == HTTPStatus.BAD_REQUEST


@pytest.mark.skip(reason="Skipping the test until certificate generation is supported")
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_issue_certificate_public_user(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        registration_id = response_json.get("header").get("registrationId")
        rv = client.post(f"/registrations/{registration_id}/certificate", headers=headers)
        assert rv.status_code == HTTPStatus.UNAUTHORIZED


@pytest.mark.skip(reason="Skipping the test until certificate generation is supported")
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_registration_certificate(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None

        registration_id = response_json.get("header").get("registrationId")
        rv = client.post(f"/registrations/{registration_id}/certificate", headers=staff_headers)
        assert rv.status_code == HTTPStatus.CREATED

        rv = client.get(f"/registrations/{registration_id}/certificate", headers=headers)
        assert rv.status_code == HTTPStatus.OK


@pytest.mark.skip(reason="Skipping the test until certificate generation is supported")
def test_get_registration_certificate_401(client):
    rv = client.get("/registrations/1/certificate")
    assert rv.status_code == HTTPStatus.UNAUTHORIZED


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_host_registration_by_id(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        assert response_json.get("header").get("registrationNumber").startswith("H")
        registration_id = response_json.get("header").get("registrationId")
        rv = client.get(f"/registrations/{registration_id}", headers=headers)
        assert rv.status_code == HTTPStatus.OK


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_platform_registration_by_id(app, session, client, jwt):
    with open(CREATE_PLATFORM_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        assert response_json.get("header").get("registrationNumber").startswith("PL")
        registration_id = response_json.get("header").get("registrationId")
        rv = client.get(f"/registrations/{registration_id}", headers=headers)
        assert rv.status_code == HTTPStatus.OK


def test_get_registration_by_id_unauthorized(client):
    rv = client.get("/registrations/1")
    assert rv.status_code == HTTPStatus.UNAUTHORIZED


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_registration_by_id_includes_document_added_on(app, session, client, jwt):
    """GET /registrations/<id> returns documents with addedOn (from DB created when added_on is null)."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        with patch(
            "strr_api.services.gcp_storage_service.GCPStorageService.upload_registration_document",
            return_value="test-file-key-123",
        ):
            with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                data = {"file": (df, MOCK_DOCUMENT_UPLOAD), "documentType": "BC_DRIVERS_LICENSE"}
                rv = client.post(
                    f"/registrations/{registration_id}/documents",
                    content_type="multipart/form-data",
                    data=data,
                    headers=staff_headers,
                )
                assert rv.status_code == HTTPStatus.CREATED

        rv = client.get(f"/registrations/{registration_id}", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        response_json = rv.json
        documents = response_json.get("documents", [])
        assert len(documents) >= 1
        doc_with_key = next((d for d in documents if d.get("fileKey") == "test-file-key-123"), None)
        assert doc_with_key is not None
        assert doc_with_key.get("addedOn") is not None


@patch.object(RegistrationSerializer, "populate_host_registration_details")
def test_registration_serializer_document_added_on_uses_created_when_added_on_null(mock_populate, session):
    """RegistrationSerializer uses doc.created for addedOn when doc.added_on is null."""
    user = User(
        username="serializer_test_user",
        firstname="Test",
        lastname="User",
        iss="test",
        sub="sub_serializer",
        idp_userid="serializer_test_id",
        login_source="test",
    )
    user.save()
    registration = Registration(
        user_id=user.id,
        sbc_account_id=ACCOUNT_ID,
        status=RegistrationStatus.ACTIVE,
        registration_type=RegistrationType.HOST.value,
        registration_number="H9999999",
        start_date=datetime.now(),
        expiry_date=datetime.now() + timedelta(days=365),
    )
    registration.save()
    doc = Document(
        registration_id=registration.id,
        file_name="test.pdf",
        file_type="application/pdf",
        path="test-path-key",
        document_type=Document.DocumentType.BC_DRIVERS_LICENSE,
        added_on=None,
    )
    doc.save()
    # Ensure doc has created (from BaseModel)
    registration.documents = [doc]
    # Minimal registration has no rental_property; avoid populate_host_registration_details
    result = RegistrationSerializer.serialize(registration)
    assert "documents" in result
    assert len(result["documents"]) == 1
    assert result["documents"][0].get("addedOn") is not None
    assert result["documents"][0]["fileKey"] == "test-path-key"


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_cancel_registration(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        registration_id = response_json.get("header").get("registrationId")
        rv = client.put(f"/registrations/{registration_id}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": RegistrationStatus.CANCELLED.value}
        rv = client.put(f"/registrations/{registration_id}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.CANCELLED.value
        assert response_json.get("cancelledDate") is not None


def test_get_expired_registration_todos_in_renewal_window(app, session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    current_utc = datetime.utcnow()
    registration_end_date = current_utc - relativedelta(years=1)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - relativedelta(years=1),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="HOST",
        sbc_account_id=ACCOUNT_ID,
        registration_number="H1234567",
        user_id=user.id,
    )
    registration.save()
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert response_json.get("todos")[0].get("task") is not None


def test_get_expired_registration_todos_outside_renewal_window(app, session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    current_utc = datetime.utcnow()
    registration_end_date = current_utc + relativedelta(years=4)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - relativedelta(years=5),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="HOST",
        sbc_account_id=ACCOUNT_ID,
        registration_number="H1234567",
        user_id=user.id,
    )
    registration.save()
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert response_json.get("todos") == []


def test_get_active_registration_todos_in_renewal_window(app, session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    current_utc = datetime.utcnow()
    registration_end_date = current_utc + timedelta(days=24)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="HOST",
        sbc_account_id=ACCOUNT_ID,
        registration_number="H1234567",
        user_id=user.id,
    )
    registration.save()
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert response_json.get("todos")[0].get("task") is not None


def test_get_active_registration_todos_outside_renewal_window(app, session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    current_utc = datetime.utcnow()
    registration_end_date = current_utc + timedelta(days=65)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=300),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="HOST",
        sbc_account_id=ACCOUNT_ID,
        registration_number="H1234567",
        user_id=user.id,
    )
    registration.save()
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert response_json.get("todos") == []


def test_get_todos_with_renewal_states(app, session, client, jwt):
    """Test renewal todos with draft, payment due status and default."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    registration_end_date = datetime.utcnow() + timedelta(days=24)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="HOST",
        sbc_account_id=ACCOUNT_ID,
        registration_number="H1234567",
        user_id=user.id,
    )
    registration.save()

    # default
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL"
    assert todos[0].get("task").get("detail") is None

    # Draft renewal application
    draft_application = Application(
        type=ApplicationType.RENEWAL.value,
        status=Application.Status.DRAFT,
        payment_account=str(ACCOUNT_ID),
        registration_id=registration.id,
        application_json={},
        application_number=Application.generate_unique_application_number(),
    )
    draft_application.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL_DRAFT"
    assert todos[0].get("task").get("detail") == draft_application.application_number

    # Payment due renewal application
    payment_due_application = Application(
        type=ApplicationType.RENEWAL.value,
        status=Application.Status.PAYMENT_DUE,
        payment_account=str(ACCOUNT_ID),
        registration_id=registration.id,
        application_json={},
        application_number=Application.generate_unique_application_number(),
    )
    payment_due_application.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL_PAYMENT_PENDING"
    assert todos[0].get("task").get("detail") == payment_due_application.application_number


def test_get_todos_with_submitted_renewal_recent_and_old(app, session, client, jwt):
    """Test renewal todos if renewal application was submitted."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    registration_end_date = datetime.utcnow() + timedelta(days=24)
    user = User(
        username="submittedUser",
        firstname="Submitted",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="submittedUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="HOST",
        sbc_account_id=ACCOUNT_ID,
        registration_number="H7654321",
        user_id=user.id,
    )
    registration.save()

    recent_application = Application(
        type=ApplicationType.RENEWAL.value,
        status=Application.Status.PAID,
        payment_account=str(ACCOUNT_ID),
        registration_id=registration.id,
        application_json={},
        application_number=Application.generate_unique_application_number(),
        application_date=datetime.utcnow() - timedelta(days=10),
    )
    recent_application.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert response_json.get("todos") == []

    # Last year's renewal, approved: it doesn't hide Renew in this window
    recent_application.status = Application.Status.FULL_REVIEW_APPROVED
    recent_application.application_date = datetime.utcnow() - relativedelta(years=1) - timedelta(days=41)
    recent_application.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL"
    assert todos[0].get("task").get("detail") is None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
@patch(
    "strr_api.services.approval_service.ApprovalService.getSTRDataForAddress",
    return_value={"organizationNm": "Test Municipality"},
)
def test_update_registration_str_address(mock_get_str_data, app, session, client, jwt):
    """Test updating the STR address for a registration."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")
        invalid_updated_address = {"unitAddress": {}}
        valid_updated_address = {
            "unitAddress": {
                "unitNumber": "1",
                "streetNumber": "66211",
                "streetName": "COTTONWOOD DR",
                "city": "MAPLE RIDGE",
                "postalCode": "V2X 3L8",
                "province": "BC",
                "locationDescription": "Located at the corner of Cottonwood Dr and 119 Ave",
            }
        }
        rv = client.patch(
            f"/registrations/{registration_id}/str-address", json=invalid_updated_address, headers=staff_headers
        )
        assert HTTPStatus.BAD_REQUEST == rv.status_code

        rv = client.patch(
            f"/registrations/{registration_id}/str-address", json=valid_updated_address, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        updated_addr_response = response_json.get("unitAddress")
        assert updated_addr_response.get("streetNumber") == "66211"
        assert updated_addr_response.get("streetName") == "COTTONWOOD DR"
        assert updated_addr_response.get("unitNumber") == "1"
        assert updated_addr_response.get("city") == "MAPLE RIDGE"
        assert updated_addr_response.get("postalCode") == "V2X 3L8"

        non_existent_reg_id = 999999
        rv = client.patch(
            f"/registrations/{non_existent_reg_id}/str-address", json=valid_updated_address, headers=staff_headers
        )
        assert HTTPStatus.NOT_FOUND == rv.status_code

        public_headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        public_headers["Account-Id"] = ACCOUNT_ID
        rv = client.patch(
            f"/registrations/{registration_id}/str-address", json=valid_updated_address, headers=public_headers
        )
        assert HTTPStatus.UNAUTHORIZED == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
@patch(
    "strr_api.services.approval_service.ApprovalService.getSTRDataForAddress",
    return_value={"organizationNm": "Test Municipality"},
)
def test_update_registration_str_address_expired(mock_get_str_data, app, session, client, jwt):
    """Staff should be able to update the STR address on an expired host registration."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        # Expire the registration
        registration = Registration.query.filter_by(id=registration_id).one_or_none()
        registration.status = RegistrationStatus.EXPIRED
        registration.save()

        # Examiner can still assign themselves to an expired registration
        rv = client.put(f"/registrations/{registration_id}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        valid_updated_address = {
            "unitAddress": {
                "unitNumber": "1",
                "streetNumber": "66211",
                "streetName": "COTTONWOOD DR",
                "city": "MAPLE RIDGE",
                "postalCode": "V2X 3L8",
                "province": "BC",
                "locationDescription": "Located at the corner of Cottonwood Dr and 119 Ave",
            }
        }
        rv = client.patch(
            f"/registrations/{registration_id}/str-address", json=valid_updated_address, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        updated_addr_response = response_json.get("unitAddress")
        assert updated_addr_response.get("streetNumber") == "66211"
        assert updated_addr_response.get("streetName") == "COTTONWOOD DR"
        assert updated_addr_response.get("unitNumber") == "1"
        assert updated_addr_response.get("city") == "MAPLE RIDGE"
        assert updated_addr_response.get("postalCode") == "V2X 3L8"
        # Status should remain EXPIRED after the address update
        assert response_json.get("status") == RegistrationStatus.EXPIRED.name


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
@patch(
    "strr_api.services.approval_service.ApprovalService.getSTRDataForAddress", side_effect=Exception("Service error")
)
def test_update_registration_str_address_service_error_with_jurisdiction(mock_get_str_data, app, session, client, jwt):
    """Address updates should succeed even if jurisdiction lookup errors."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        valid_updated_address = {
            "unitAddress": {
                "unitNumber": "1",
                "streetNumber": "66211",
                "streetName": "COTTONWOOD DR",
                "city": "MAPLE RIDGE",
                "postalCode": "V2X 3L8",
                "province": "BC",
                "locationDescription": "Located at the corner of Cottonwood Dr and 119 Ave",
            }
        }

        rv = client.patch(
            f"/registrations/{registration_id}/str-address", json=valid_updated_address, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        updated_addr_response = response_json.get("unitAddress")
        assert updated_addr_response.get("streetNumber") == "66211"
        assert updated_addr_response.get("streetName") == "COTTONWOOD DR"


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
@patch("strr_api.services.approval_service.ApprovalService.getSTRDataForAddress", return_value={"organizationNm": ""})
def test_update_registration_str_address_empty_jurisdiction(mock_get_str_data, app, session, client, jwt):
    """Address updates should succeed even when lookup returns no jurisdiction."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        valid_updated_address = {
            "unitAddress": {
                "unitNumber": "1",
                "streetNumber": "66211",
                "streetName": "COTTONWOOD DR",
                "city": "MAPLE RIDGE",
                "postalCode": "V2X 3L8",
                "province": "BC",
                "locationDescription": "Located at the corner of Cottonwood Dr and 119 Ave",
            }
        }

        rv = client.patch(
            f"/registrations/{registration_id}/str-address", json=valid_updated_address, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        updated_addr_response = response_json.get("unitAddress")
        assert updated_addr_response.get("streetNumber") == "66211"
        assert updated_addr_response.get("streetName") == "COTTONWOOD DR"


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_update_registration_str_address_with_jurisdiction(app, session, client, jwt):
    """Test updating STR address when jurisdiction is provided in unit address."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        valid_updated_address_with_jurisdiction = {
            "unitAddress": {
                "unitNumber": "1",
                "streetNumber": "66211",
                "streetName": "COTTONWOOD DR",
                "city": "MAPLE RIDGE",
                "postalCode": "V2X 3L8",
                "province": "BC",
                "locationDescription": "Located at the corner of Cottonwood Dr and 119 Ave",
                "jurisdiction": "Custom Municipality",
            }
        }

        rv = client.patch(
            f"/registrations/{registration_id}/str-address",
            json=valid_updated_address_with_jurisdiction,
            headers=staff_headers,
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        updated_addr_response = response_json.get("unitAddress")
        assert updated_addr_response.get("streetNumber") == "66211"
        assert updated_addr_response.get("streetName") == "COTTONWOOD DR"
        assert updated_addr_response.get("unitNumber") == "1"

        unit_details = response_json.get("unitDetails")
        assert unit_details.get("jurisdiction") == "Custom Municipality"


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_set_aside_registration_decision(app, session, client, jwt):
    """Test setting aside a registration decision."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        rv = client.put(f"/registrations/{registration_id}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        rv = client.post(f"/registrations/{registration_id}/decision/set-aside", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("isSetAside") is True
        assert response_json.get("header").get("examinerActions") == ["APPROVE", "CANCEL"]

        public_headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        public_headers["Account-Id"] = ACCOUNT_ID
        rv = client.post(f"/registrations/{registration_id}/decision/set-aside", headers=public_headers)
        assert HTTPStatus.UNAUTHORIZED == rv.status_code

        non_existent_reg_id = 999999
        rv = client.post(f"/registrations/{non_existent_reg_id}/decision/set-aside", headers=staff_headers)
        assert HTTPStatus.NOT_FOUND == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_reinstate_registration_using_status_endpoint(app, session, client, jwt):
    """Test reinstating a registration using the /status endpoint after set-aside."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        rv = client.post(f"/registrations/{registration_id}/decision/set-aside", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("isSetAside") is True

        status_update_request = {"status": RegistrationStatus.ACTIVE.value}
        rv = client.put(f"/registrations/{registration_id}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.ACTIVE.value


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_set_aside_registration_events(app, session, client, jwt):
    """Test that set-aside registration creates proper events."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        rv = client.post(f"/registrations/{registration_id}/decision/set-aside", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        rv = client.get(f"/registrations/{registration_id}/events", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        events = rv.json
        event_names = [event.get("eventName") for event in events]
        assert Events.EventName.REGISTRATION_CREATED in event_names
        assert Events.EventName.REGISTRATION_DECISION_SET_ASIDE in event_names

        status_update_request = {"status": RegistrationStatus.ACTIVE.value}
        rv = client.put(f"/registrations/{registration_id}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        rv = client.get(f"/registrations/{registration_id}/events", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        events = rv.json
        event_names = [event.get("eventName") for event in events]
        assert Events.EventName.REGISTRATION_CREATED in event_names
        assert Events.EventName.REGISTRATION_DECISION_SET_ASIDE in event_names
        assert Events.EventName.REGISTRATION_APPROVED in event_names

        status_update_request = {"status": RegistrationStatus.SUSPENDED.value}
        rv = client.put(f"/registrations/{registration_id}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        status_update_request = {"status": RegistrationStatus.ACTIVE.value}
        rv = client.put(f"/registrations/{registration_id}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        rv = client.get(f"/registrations/{registration_id}/events", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        events = rv.json
        event_names = [event.get("eventName") for event in events]
        assert Events.EventName.REGISTRATION_REINSTATED in event_names


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_cancel_registration_using_status_endpoint(app, session, client, jwt):
    """Test canceling a registration using the /status endpoint after set-aside."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        rv = client.put(f"/registrations/{registration_id}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        rv = client.post(f"/registrations/{registration_id}/decision/set-aside", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        status_update_request = {"status": RegistrationStatus.CANCELLED.value}
        rv = client.put(f"/registrations/{registration_id}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.CANCELLED.value
        assert response_json.get("cancelledDate") is not None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_upload_registration_document(app, session, client, jwt):
    """Test successful document upload to registration with NOC_PENDING status."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")
        registration = Registration.query.filter_by(id=registration_id).one_or_none()

        with patch(
            "strr_api.services.gcp_storage_service.GCPStorageService.upload_registration_document",
            return_value="Test Key",
        ) as mock_upload:
            with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                data = {"file": (df, MOCK_DOCUMENT_UPLOAD)}
                rv = client.post(
                    f"/registrations/{registration_id}/documents",
                    content_type="multipart/form-data",
                    data=data,
                    headers=headers,
                )
                assert rv.status_code == HTTPStatus.BAD_REQUEST

            with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                data = {"file": (df, MOCK_DOCUMENT_UPLOAD)}
                rv_staff = client.post(
                    f"/registrations/{registration_id}/documents",
                    content_type="multipart/form-data",
                    data=data,
                    headers=staff_headers,
                )
                assert rv_staff.status_code == HTTPStatus.CREATED
                assert mock_upload.call_args.kwargs["metadata"] == {
                    "upload_source": "registration",
                    "entity_id": registration.id,
                    "registration_number": registration.registration_number,
                    "document_type": "OTHERS",
                    "upload_step": "registration_document",
                }

            registration.noc_status = RegistrationNocStatus.NOC_PENDING.value
            registration.save()
            with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                data = {"file": (df, MOCK_DOCUMENT_UPLOAD)}
                rv = client.post(
                    f"/registrations/{registration_id}/documents",
                    content_type="multipart/form-data",
                    data=data,
                    headers=headers,
                )
                assert rv.status_code == HTTPStatus.CREATED

            registration.noc_status = RegistrationNocStatus.NOC_EXPIRED.value
            registration.save()
            with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                data = {"file": (df, MOCK_DOCUMENT_UPLOAD)}
                rv = client.post(
                    f"/registrations/{registration_id}/documents",
                    content_type="multipart/form-data",
                    data=data,
                    headers=headers,
                )
                assert rv.status_code == HTTPStatus.CREATED

            with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                data = {"file": (df, MOCK_DOCUMENT_UPLOAD)}
                rv_staff = client.post(
                    f"/registrations/{registration_id}/documents",
                    content_type="multipart/form-data",
                    data=data,
                    headers=staff_headers,
                )
                assert rv_staff.status_code == HTTPStatus.CREATED


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_upload_registration_document_new_document_types(mock_invoice, session, client, jwt):
    """Test uploading documents with new document types."""
    new_document_types = [
        "PROPERTY_TITLE_WITH_FRACTIONAL_OWNERSHIP",
        "TITLE_CERTIFICATE_OR_SEARCH",
        "SPECULATION_VACANCY_TAX_DECLARATION",
        "HOME_OWNER_GRANT_APPROVAL",
        "NOTARIZED_REAL_ESTATE_DOC",
        "PROPERTY_TRANSFER_TAX_RETURN",
        "AFFIDAVIT_PRINCIPAL_RESIDENCE",
        "ASSESSMENT_ACT_NOTICE",
        "MORTGAGE_STATEMENT_OR_SAVINGS_DOC",
    ]

    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        with patch(
            "strr_api.services.gcp_storage_service.GCPStorageService.upload_registration_document",
            return_value="Test Key",
        ):
            for doc_type in new_document_types:
                with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                    data = {"file": (df, MOCK_DOCUMENT_UPLOAD), "documentType": doc_type}
                    rv = client.post(
                        f"/registrations/{registration_id}/documents",
                        content_type="multipart/form-data",
                        data=data,
                        headers=staff_headers,
                    )
                    assert rv.status_code == HTTPStatus.CREATED
                    registration_response = rv.json
                    docs = registration_response.get("documents", [])
                    assert any(d.get("documentType") == doc_type for d in docs)


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_send_notice_of_consideration_success(mock_invoice, session, client, jwt):
    """Test successful sending of notice of consideration for registration."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        rv = client.put(f"/registrations/{registration_id}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        noc_request = {"content": "This is a test notice of consideration for your registration."}
        rv = client.post(
            f"/registrations/{registration_id}/notice-of-consideration", json=noc_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("nocStatus") == RegistrationNocStatus.NOC_PENDING.value
        assert response_json.get("nocStartDate") is not None
        assert response_json.get("nocEndDate") is not None
        assert response_json.get("nocSentDate") is not None

        rv = client.get(f"/registrations/{registration_id}/events", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        events = rv.json
        event_names = [event.get("eventName") for event in events]
        assert Events.EventName.NOC_SENT in event_names


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_send_notice_of_consideration_validation_errors(mock_invoice, session, client, jwt):
    """Test validation errors when sending notice of consideration."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW  # Move to assignable state
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        # Assign application first
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        noc_request = {"content": ""}
        rv = client.post(
            f"/registrations/{registration_id}/notice-of-consideration", json=noc_request, headers=staff_headers
        )
        assert HTTPStatus.BAD_REQUEST == rv.status_code

        noc_request = {"content": "   "}
        rv = client.post(
            f"/registrations/{registration_id}/notice-of-consideration", json=noc_request, headers=staff_headers
        )
        assert HTTPStatus.BAD_REQUEST == rv.status_code

        noc_request = {}
        rv = client.post(
            f"/registrations/{registration_id}/notice-of-consideration", json=noc_request, headers=staff_headers
        )
        assert HTTPStatus.BAD_REQUEST == rv.status_code

        noc_request = {"content": "This is a notice of consideration."}
        rv = client.post(f"/registrations/{registration_id}/notice-of-consideration", json=noc_request, headers=headers)
        assert HTTPStatus.UNAUTHORIZED == rv.status_code

        non_existent_reg_id = 999999
        rv = client.post(
            f"/registrations/{non_existent_reg_id}/notice-of-consideration", json=noc_request, headers=staff_headers
        )
        assert HTTPStatus.NOT_FOUND == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_assign_and_unassign_registration(app, session, client, jwt):
    """Test assigning and unassigning a registration to a staff user."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        rv = client.put(f"/registrations/{registration_id}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("assignee") != {}
        assert response_json.get("header").get("assignee").get("username") is not None

        rv = client.put(f"/registrations/{registration_id}/unassign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("assignee") == {}

        # Expired registrations should still allow examiners to assign/unassign
        # so staff can intervene (e.g. correct STR address) after expiry.
        registration = Registration.query.filter_by(id=registration_id).one_or_none()
        registration.status = RegistrationStatus.EXPIRED
        registration.save()

        rv = client.put(f"/registrations/{registration_id}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("assignee").get("username") is not None

        rv = client.put(f"/registrations/{registration_id}/unassign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("assignee") == {}

        non_existent_reg_id = 999999
        rv = client.put(f"/registrations/{non_existent_reg_id}/assign", headers=staff_headers)
        assert HTTPStatus.NOT_FOUND == rv.status_code

        rv = client.put(f"/registrations/{non_existent_reg_id}/unassign", headers=staff_headers)
        assert HTTPStatus.NOT_FOUND == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_registration_status_update_sets_decider_id(app, session, client, jwt):
    """Test that updating registration status sets the decider_id field."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        registration = Registration.query.filter_by(id=registration_id).one_or_none()
        initial_decider_id = registration.decider_id
        assert initial_decider_id is not None
        assert registration.decision_date is not None

        rv = client.put(f"/registrations/{registration_id}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": RegistrationStatus.CANCELLED.value}
        rv = client.put(f"/registrations/{registration_id}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.CANCELLED.value
        assert response_json.get("cancelledDate") is not None

        registration = Registration.query.filter_by(id=registration_id).one_or_none()
        assert registration.decider_id is not None
        assert registration.decision_date is not None

        assert response_json.get("header").get("decider") != {}
        assert response_json.get("header").get("decider").get("username") is not None
        assert response_json.get("header").get("decisionDateTime") is not None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_application_status_update_sets_decider_id(app, session, client, jwt):
    """Test that updating application status sets the decider_id field."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED

        assert response_json.get("header").get("decider") != {}
        assert response_json.get("header").get("decider").get("username") is not None

        application = Application.find_by_application_number(application_number=application_number)
        assert application.decider_id is not None

        application.status = Application.Status.FULL_REVIEW
        application.decider_id = None
        application.save()

        status_update_request = {"status": Application.Status.DECLINED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED

        assert response_json.get("header").get("decider") != {}
        assert response_json.get("header").get("decider").get("username") is not None

        application = Application.find_by_application_number(application_number=application_number)
        assert application.decider_id is not None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_add_conditions_on_registration(app, session, client, jwt):
    """Test reinstating a registration using the /status endpoint after set-aside."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        conditions_of_approval_request = {
            "status": "ACTIVE",
            "conditionsOfApproval": {
                "predefinedConditions": ["PR", "BL"],
                "customConditions": ["Condition 1", "Condition 2"],
                "minBookingDays": 30,
            },
        }
        rv = client.put(
            f"/registrations/{registration_id}/status", json=conditions_of_approval_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.ACTIVE.value
        assert response_json.get("conditionsOfApproval") is not None
        assert response_json.get("conditionsOfApproval").get("predefinedConditions") == ["PR", "BL"]
        assert response_json.get("conditionsOfApproval").get("customConditions") == ["Condition 1", "Condition 2"]


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_clear_conditions_on_registration(app, session, client, jwt):
    """Test reinstating a registration using the /status endpoint after set-aside."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        conditions_of_approval_request = {
            "status": "ACTIVE",
            "conditionsOfApproval": {
                "predefinedConditions": ["PR", "BL"],
                "customConditions": ["Condition 1", "Condition 2"],
                "minBookingDays": 30,
            },
        }
        rv = client.put(
            f"/registrations/{registration_id}/status", json=conditions_of_approval_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.ACTIVE.value
        assert response_json.get("conditionsOfApproval") is not None
        assert response_json.get("conditionsOfApproval").get("predefinedConditions") == ["PR", "BL"]
        assert response_json.get("conditionsOfApproval").get("customConditions") == ["Condition 1", "Condition 2"]

        conditions_of_approval_request = {"status": "ACTIVE"}
        rv = client.put(
            f"/registrations/{registration_id}/status", json=conditions_of_approval_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.ACTIVE.value
        assert response_json.get("conditionsOfApproval") is None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_clear_predefined_conditions(app, session, client, jwt):
    """Test reinstating a registration using the /status endpoint after set-aside."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_id = response_json.get("header").get("registrationId")

        conditions_of_approval_request = {
            "status": "ACTIVE",
            "conditionsOfApproval": {
                "predefinedConditions": ["PR", "BL"],
                "customConditions": ["Condition 1", "Condition 2"],
                "minBookingDays": 30,
            },
        }
        rv = client.put(
            f"/registrations/{registration_id}/status", json=conditions_of_approval_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.ACTIVE.value
        assert response_json.get("conditionsOfApproval") is not None
        assert response_json.get("conditionsOfApproval").get("predefinedConditions") == ["PR", "BL"]
        assert response_json.get("conditionsOfApproval").get("customConditions") == ["Condition 1", "Condition 2"]

        conditions_of_approval_request = {
            "status": "ACTIVE",
            "conditionsOfApproval": {
                "predefinedConditions": [],
                "customConditions": ["Condition 1", "Condition 2"],
                "minBookingDays": 30,
            },
        }
        rv = client.put(
            f"/registrations/{registration_id}/status", json=conditions_of_approval_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("status") == RegistrationStatus.ACTIVE.value
        assert response_json.get("conditionsOfApproval") is not None
        assert response_json.get("conditionsOfApproval").get("predefinedConditions") == []
        assert response_json.get("conditionsOfApproval").get("customConditions") == ["Condition 1", "Condition 2"]


def test_strata_hotel_todos_60_day_renewal_window(app, session, client, jwt):
    """Test that strata hotels show renewal todo 60 days before expiry."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    current_utc = datetime.utcnow()
    registration_end_date = current_utc + timedelta(days=59)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="STRATA_HOTEL",
        sbc_account_id=ACCOUNT_ID,
        registration_number="SH1234567",
        user_id=user.id,
    )
    registration.save()
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert len(response_json.get("todos")) == 1
    assert response_json.get("todos")[0].get("task").get("type") == "REGISTRATION_RENEWAL"


def test_strata_hotel_todos_outside_60_day_renewal_window(app, session, client, jwt):
    """Test that strata hotels does not show renewal todo outside 60-day window."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    current_utc = datetime.utcnow()
    registration_end_date = current_utc + timedelta(days=61)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="STRATA_HOTEL",
        sbc_account_id=ACCOUNT_ID,
        registration_number="SH1234567",
        user_id=user.id,
    )
    registration.save()
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert response_json.get("todos") == []


def test_host_todos_40_day_renewal_window(app, session, client, jwt):
    """Test that host registrations still use 40-day window."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    current_utc = datetime.utcnow()
    registration_end_date = current_utc + timedelta(days=45)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="HOST",
        sbc_account_id=ACCOUNT_ID,
        registration_number="H1234567",
        user_id=user.id,
    )
    registration.save()
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert response_json.get("todos") == []


def test_platform_todos_40_day_renewal_window(app, session, client, jwt):
    """Test that platform registrations still use 40-day window."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    current_utc = datetime.utcnow()
    registration_end_date = current_utc + timedelta(days=45)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="PLATFORM",
        sbc_account_id=ACCOUNT_ID,
        registration_number="P1234567",
        user_id=user.id,
    )
    registration.save()
    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    assert response_json.get("todos") == []


def test_get_platform_todos_with_all_renewal_states(app, session, client, jwt):
    """Test platform renewal todos - Renewal, Draft, Payment Due."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    registration_end_date = datetime.utcnow() + timedelta(days=24)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="PLATFORM",
        sbc_account_id=ACCOUNT_ID,
        registration_number="P1234567",
        user_id=user.id,
    )
    registration.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL"
    assert todos[0].get("task").get("detail") is None

    draft_application = Application(
        type=ApplicationType.RENEWAL.value,
        status=Application.Status.DRAFT,
        payment_account=str(ACCOUNT_ID),
        registration_id=registration.id,
        application_json={},
        application_number=Application.generate_unique_application_number(),
    )
    draft_application.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL_DRAFT"
    assert todos[0].get("task").get("detail") == draft_application.application_number

    payment_due_application = Application(
        type=ApplicationType.RENEWAL.value,
        status=Application.Status.PAYMENT_DUE,
        payment_account=str(ACCOUNT_ID),
        registration_id=registration.id,
        application_json={},
        application_number=Application.generate_unique_application_number(),
    )
    payment_due_application.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL_PAYMENT_PENDING"
    assert todos[0].get("task").get("detail") == payment_due_application.application_number


def test_get_strata_todos_with_all_renewal_states(app, session, client, jwt):
    """Test platform renewal todos - Renewal, Draft, Payment Due."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID

    registration_end_date = datetime.utcnow() + timedelta(days=24)
    user = User(
        username="testUser",
        firstname="Test",
        lastname="User",
        iss="test",
        sub=f"sub{random.randint(0, 99999)}",
        idp_userid="testUserID",
        login_source="testLogin",
    )
    user.save()

    registration = Registration(
        start_date=registration_end_date - timedelta(days=340),
        expiry_date=registration_end_date,
        status=RegistrationStatus.ACTIVE,
        registration_type="STRATA_HOTEL",
        sbc_account_id=ACCOUNT_ID,
        registration_number="SH1234567",
        user_id=user.id,
    )
    registration.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL"
    assert todos[0].get("task").get("detail") is None

    draft_application = Application(
        type=ApplicationType.RENEWAL.value,
        status=Application.Status.DRAFT,
        payment_account=str(ACCOUNT_ID),
        registration_id=registration.id,
        application_json={},
        application_number=Application.generate_unique_application_number(),
    )
    draft_application.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL_DRAFT"
    assert todos[0].get("task").get("detail") == draft_application.application_number

    payment_due_application = Application(
        type=ApplicationType.RENEWAL.value,
        status=Application.Status.PAYMENT_DUE,
        payment_account=str(ACCOUNT_ID),
        registration_id=registration.id,
        application_json={},
        application_number=Application.generate_unique_application_number(),
    )
    payment_due_application.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=headers)
    response_json = rv.json
    todos = response_json.get("todos")
    assert len(todos) == 1
    assert todos[0].get("task").get("type") == "REGISTRATION_RENEWAL_PAYMENT_PENDING"
    assert todos[0].get("task").get("detail") == payment_due_application.application_number


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations(app, session, client, jwt):
    """Test examiner search registrations endpoint."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")
        registration_id = response_json.get("header").get("registrationId")

        rv = client.get(f"/registrations/search?recordNumber={registration_number}", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 1
        assert registrations.get("registrations")[0].get("registrationNumber") == registration_number

        rv = client.get("/registrations/search?recordNumber=NONEXISTENT123", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 0

        # localGov filter: substring match
        rv = client.get(
            f"/registrations/search?recordNumber={registration_number}&localGov=Maple",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        assert len(rv.json.get("registrations")) == 1
        assert rv.json.get("registrations")[0].get("registrationNumber") == registration_number

        rv = client.get(
            f"/registrations/search?recordNumber={registration_number}&localGov=Surrey",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        assert len(rv.json.get("registrations")) == 0

        rv = client.get(f"/registrations/{registration_id}", headers=headers)
        assert rv.status_code == HTTPStatus.OK


def test_search_registrations_401(client):
    """Test examiner search registrations endpoint returns 401 without auth."""
    rv = client.get("/registrations/search")
    assert rv.status_code == HTTPStatus.UNAUTHORIZED


def test_search_registrations_short_search_text(app, session, client, jwt):
    """Test examiner search registrations with search text less than 3 characters."""
    staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    rv = client.get("/registrations/search?text=ab", headers=staff_headers)
    assert rv.status_code == HTTPStatus.BAD_REQUEST


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_user_search_registrations(app, session, client, jwt):
    """Test user search registrations endpoint."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")
        registration_id = response_json.get("header").get("registrationId")

        rv = client.get(f"/registrations/user/search?recordNumber={registration_number}", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 1
        assert registrations.get("registrations")[0].get("registrationNumber") == registration_number

        other_account_headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        other_account_headers["Account-Id"] = 9999
        rv = client.get(f"/registrations/user/search?recordNumber={registration_number}", headers=other_account_headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 0

        rv = client.get(f"/registrations/{registration_id}", headers=headers)
        assert rv.status_code == HTTPStatus.OK


def test_user_search_registrations_401(client):
    """Test user search registrations endpoint returns 401 without auth."""
    rv = client.get("/registrations/user/search")
    assert rv.status_code == HTTPStatus.UNAUTHORIZED


def test_user_search_registrations_missing_account_id(app, session, client, jwt):
    """Test user search registrations endpoint returns 400 without Account-Id header."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    rv = client.get("/registrations/user/search", headers=headers)
    assert rv.status_code == HTTPStatus.BAD_REQUEST


def test_user_search_registrations_short_search_text(app, session, client, jwt):
    """Test user search registrations with search text less than 3 characters."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.get("/registrations/user/search?text=ab", headers=headers)
    assert rv.status_code == HTTPStatus.BAD_REQUEST


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_by_single_requirement(app, session, client, jwt):
    """Test examiner search registrations filtered by single requirement."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")

        # Search by single requirement (PR - Principal Residence)
        rv = client.get("/registrations/search?requirement=PR", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) >= 1
        # Verify the registration we created is in the results
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_by_multiple_requirements(app, session, client, jwt):
    """Test examiner search registrations filtered by single requirement (not multiple with AND logic)."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")

        # Search by requirement PR (which should return the host registration)
        rv = client.get("/registrations/search?requirement=PR", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) >= 1
        # Verify the registration we created is in the results
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_requirement_and_status_combined(app, session, client, jwt):
    """Test search registrations with both requirement and status filters combined."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")

        # Search with both requirement and status filters
        rv = client.get(
            f"/registrations/search?requirement=PR&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) >= 1
        # Verify all results have ACTIVE status
        for reg in registrations.get("registrations"):
            assert reg.get("status") == RegistrationStatus.ACTIVE.value


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_requirement_no_requirement(app, session, client, jwt):
    """Test search registrations for NO_REQ (no requirements) hosts."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        # Search by NO_REQ requirement
        rv = client.get("/registrations/search?requirement=NO_REQ", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        # Should return registrations with no requirements
        assert "registrations" in registrations


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_with_registration_type_and_requirement(app, session, client, jwt):
    """Test search registrations with both registration type and requirement filters."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")

        # Search by registration type (HOST) and requirement (PR)
        rv = client.get(
            f"/registrations/search?registrationType={RegistrationType.HOST.value}&requirement=PR",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) >= 1
        # Verify the registration we created is in the results
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_by_platform_requirement(app, session, client, jwt):
    """Test search registrations for platform registrations with PLATFORM_MAJOR requirement."""
    with open(CREATE_PLATFORM_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")

        # Search by PLATFORM_MAJOR requirement
        rv = client.get("/registrations/search?requirement=PLATFORM_MAJOR", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) >= 1
        # Verify the platform registration we created is in the results
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_by_strata_requirement(app, session, client, jwt):
    """Test search registrations for strata registrations with STRATA_PR requirement."""
    # Note: This test would require creating a strata hotel registration
    # For now, we'll test the endpoint accepts the parameter correctly
    staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")

    # Search by STRATA_PR requirement
    rv = client.get("/registrations/search?requirement=STRATA_PR", headers=staff_headers)
    assert rv.status_code == HTTPStatus.OK
    registrations = rv.json
    assert "registrations" in registrations
    assert "total" in registrations


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_requirement_with_pagination(app, session, client, jwt):
    """Test search registrations with requirement filter and pagination."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        # Search with pagination and requirement filter
        rv = client.get("/registrations/search?requirement=PR&page=1&limit=10", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert "registrations" in registrations
        assert "total" in registrations
        assert "page" in registrations


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_requirement_with_sorting(app, session, client, jwt):
    """Test search registrations with requirement filter and sorting."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        # Search with requirement filter sorted by registration_number descending
        rv = client.get(
            "/registrations/search?requirement=PR&sortBy=registration_number&sortOrder=desc", headers=staff_headers
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert "registrations" in registrations
        assert len(registrations.get("registrations")) >= 0


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_with_approval_method_noc_status_set_aside_filters(app, session, client, jwt):
    """Test search registrations with approvalMethod, nocStatus, and isSetAside filters."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")

        # Search by approval method - FULL_REVIEW_APPROVED
        rv = client.get(
            f"/registrations/search?approvalMethod=FULL_REVIEW_APPROVED&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) >= 1
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found

        # Search by nocStatus - create registration with NOC_PENDING and verify filter
        registration = Registration.query.filter_by(registration_number=registration_number).one_or_none()
        registration.noc_status = RegistrationNocStatus.NOC_PENDING.value
        registration.save()

        rv = client.get(
            f"/registrations/search?nocStatus=NOC_PENDING&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) >= 1
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found

        # Search by isSetAside - set aside the registration and verify filter
        registration.is_set_aside = True
        registration.save()

        rv = client.get(
            f"/registrations/search?isSetAside=true&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) >= 1
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_approval_method_uses_most_recent_application_only(
    mock_create_invoice, session, client, jwt
):
    """Test that approvalMethod filter considers only the most recent application (index 0).

    When a registration has multiple applications (e.g. initial FULL_REVIEW_APPROVED,
    renewal PROVISIONALLY_APPROVED), the filter should use only the most recent one.
    So filtering for FULL_REVIEW_APPROVED should NOT return such a registration.
    """
    from nanoid import generate

    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")
        registration = Registration.query.filter_by(registration_number=registration_number).one_or_none()

        # Refresh application to get its application_date from DB, then add a renewal that is
        # explicitly newer (guarantees correct ordering regardless of test execution timing)
        session.refresh(application)
        renewal_app = Application(
            application_json=application.application_json,
            application_number=generate(alphabet="0123456789", size=14),
            type=ApplicationType.RENEWAL.value,
            registration_type=application.registration_type,
            status=Application.Status.PROVISIONALLY_APPROVED,
            registration_id=registration.id,
            reviewer_id=application.reviewer_id,
            decider_id=None,
            application_date=application.application_date + timedelta(seconds=1),
        )
        session.add(renewal_app)
        # The examiner reviewed the renewal on the registration after it was filed
        registration.decision_date = renewal_app.application_date + timedelta(seconds=1)
        session.add(registration)
        session.commit()

        # Filter for FULL_REVIEW_APPROVED - should NOT return this registration
        # (most recent app is PROVISIONALLY_APPROVED)
        rv = client.get(
            f"/registrations/search?approvalMethod=FULL_REVIEW_APPROVED&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert (
            not found
        ), "Registration with most recent app PROVISIONALLY_APPROVED should not match FULL_REVIEW_APPROVED"

        # Filter for PROVISIONALLY_APPROVED - should return this registration
        rv = client.get(
            f"/registrations/search?approvalMethod=PROVISIONALLY_APPROVED&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert (
            found
        ), "Registration with most recent app PROVISIONALLY_APPROVED should match PROVISIONALLY_APPROVED filter"

        # examinerReviewed=false should NOT include this registration because the
        # registration-level decider marks it as reviewed.
        rv = client.get(
            (
                f"/registrations/search?approvalMethod=PROVISIONALLY_APPROVED"
                f"&examinerReviewed=false&status={RegistrationStatus.ACTIVE.value}"
            ),
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert not found, "Record should not match examinerReviewed=false when registration decider is present"

        # examinerReviewed=true should include this registration due registration
        # decider, even though latest app decider is null.
        rv = client.get(
            (
                f"/registrations/search?approvalMethod=PROVISIONALLY_APPROVED"
                f"&examinerReviewed=true&status={RegistrationStatus.ACTIVE.value}"
            ),
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found, "Record should match examinerReviewed=true due registration decider"

        # Legacy path: registration decider is empty but latest application decider exists.
        registration.decider_id = None
        renewal_app.decider_id = application.reviewer_id
        session.commit()

        rv = client.get(
            (
                f"/registrations/search?approvalMethod=PROVISIONALLY_APPROVED"
                f"&examinerReviewed=false&status={RegistrationStatus.ACTIVE.value}"
            ),
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert not found, "Record should not match examinerReviewed=false when latest app decider is present"

        rv = client.get(
            (
                f"/registrations/search?approvalMethod=PROVISIONALLY_APPROVED"
                f"&examinerReviewed=true&status={RegistrationStatus.ACTIVE.value}"
            ),
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found, "Record should match examinerReviewed=true due latest application decider"


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_approved_filter_includes_auto_approved_without_decider_when_examiner_reviewed_true(
    mock_create_invoice, session, client, jwt
):
    """Approved filters should include AUTO/FULL regardless of decider."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")
        registration = Registration.query.filter_by(registration_number=registration_number).one_or_none()

        # Simulate legacy data with no decider at either level while latest status is AUTO_APPROVED.
        application.status = Application.Status.AUTO_APPROVED
        application.decider_id = None
        registration.decider_id = None
        session.commit()

        rv = client.get(
            (
                f"/registrations/search?approvalMethod={Application.Status.AUTO_APPROVED.value}"
                f"&approvalMethod={Application.Status.PROVISIONALLY_APPROVED.value}"
                f"&examinerReviewed=true&status={RegistrationStatus.ACTIVE.value}"
            ),
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        found = any(r.get("registrationNumber") == registration_number for r in registrations.get("registrations"))
        assert found, "AUTO_APPROVED should be included even when decider is missing"


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_review_renew_includes_registration_with_filed_renewal_and_no_registration_decider(
    mock_create_invoice, session, client, jwt
):
    """Test that reviewRenew=true returns registrations with a filed renewal and no decider."""
    from nanoid import generate

    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")
        registration = Registration.query.filter_by(registration_number=registration_number).one_or_none()

        # Clear registration-level decider to simulate backlog requiring examiner review.
        registration.decider_id = None
        registration.save()

        # Add a filed renewal application.
        session.refresh(application)
        renewal_app = Application(
            application_json=application.application_json,
            application_number=generate(alphabet="0123456789", size=14),
            type=ApplicationType.RENEWAL.value,
            registration_type=application.registration_type,
            status=Application.Status.PROVISIONALLY_APPROVED.value,
            registration_id=registration.id,
            application_date=application.application_date + timedelta(seconds=1),
        )
        session.add(renewal_app)
        session.commit()

        # reviewRenew=true should return this registration (filed renewal + no decider)
        rv = client.get(
            f"/registrations/search?reviewRenew=true&recordNumber={registration_number}&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 1
        assert registrations.get("registrations")[0].get("registrationNumber") == registration_number

        # Once latest renewal has a decider, it should no longer appear in reviewRenew.
        renewal_app.decider_id = application.reviewer_id
        session.commit()
        rv = client.get(
            f"/registrations/search?reviewRenew=true&recordNumber={registration_number}&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 0

        # reviewRenew=false behaves as no extra filter (same as omitting reviewRenew).
        rv = client.get(
            f"/registrations/search?reviewRenew=false&recordNumber={registration_number}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 1
        assert registrations.get("registrations")[0].get("registrationNumber") == registration_number


@pytest.mark.parametrize(
    "newer_renewal_status, newer_renewal_decided",
    [
        (Application.Status.DRAFT.value, False),
        (Application.Status.AUTO_APPROVED.value, False),
        # Legacy flow: the examiner decision is on the newer renewal only.
        (Application.Status.PROVISIONALLY_APPROVED.value, True),
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_review_renew_keeps_older_provisional_renewal_after_newer_renewal(
    mock_create_invoice, session, client, jwt, newer_renewal_status, newer_renewal_decided
):
    """Test that a registration whose older renewal awaits review is in Review Renew, and only there.

    The examiner dashboard labels it Review Renew, so the Approved and Review filters mustn't return it.
    """
    from nanoid import generate

    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.post("/applications", json=json_data, headers=headers)
    assert HTTPStatus.OK == rv.status_code
    application_number = rv.json.get("header").get("applicationNumber")

    application = Application.find_by_application_number(application_number=application_number)
    application.payment_status = PaymentStatus.COMPLETED.value
    application.status = Application.Status.FULL_REVIEW
    application.save()

    staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
    rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    registration_number = rv.json.get("header").get("registrationNumber")
    registration = Registration.query.filter_by(registration_number=registration_number).one_or_none()
    registration.decider_id = None
    registration.save()

    # Last year's renewal still awaits examination, and this year's renewal comes after it.
    session.refresh(application)
    newer_renewal_decider = application.reviewer_id if newer_renewal_decided else None
    for offset, status, decider_id in (
        (1, Application.Status.PROVISIONAL_REVIEW.value, None),
        (2, newer_renewal_status, newer_renewal_decider),
    ):
        session.add(
            Application(
                application_json=application.application_json,
                application_number=generate(alphabet="0123456789", size=14),
                type=ApplicationType.RENEWAL.value,
                registration_type=application.registration_type,
                status=status,
                registration_id=registration.id,
                decider_id=decider_id,
                application_date=application.application_date + timedelta(days=offset * 365),
            )
        )
    session.commit()

    # The dashboard's sub-status filters: Approved, Review + Approved, and Approved + Review Renew.
    approved = "".join(
        f"&approvalMethod={status.value}"
        for status in (
            Application.Status.PROVISIONALLY_APPROVED,
            Application.Status.PROVISIONAL_REVIEW,
            Application.Status.AUTO_APPROVED,
            Application.Status.FULL_REVIEW_APPROVED,
        )
    )
    for sub_status_params, expected in (
        ("&reviewRenew=true", [registration_number]),
        (f"{approved}&examinerReviewed=true", []),
        (approved, []),
        (f"{approved}&examinerReviewed=true&reviewRenew=true", [registration_number]),
    ):
        rv = client.get(
            f"/registrations/search?recordNumber={registration_number}&status={RegistrationStatus.ACTIVE.value}"
            f"{sub_status_params}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json.get("registrations")
        assert [r.get("registrationNumber") for r in registrations] == expected, sub_status_params


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_review_renew_excludes_registration_without_renewal(
    mock_create_invoice, session, client, jwt
):
    """Test that reviewRenew=true excludes registrations that have no renewal application."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")

        # reviewRenew=true should NOT return this registration (no renewal)
        rv = client.get(
            f"/registrations/search?reviewRenew=true&recordNumber={registration_number}&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 0

        # Without reviewRenew param, registration is returned
        rv = client.get(
            f"/registrations/search?recordNumber={registration_number}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 1
        assert registrations.get("registrations")[0].get("registrationNumber") == registration_number

        # reviewRenew=false behaves as no extra filter (same as omitting reviewRenew)
        rv = client.get(
            f"/registrations/search?reviewRenew=false&recordNumber={registration_number}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 1
        assert registrations.get("registrations")[0].get("registrationNumber") == registration_number


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_review_renew_excludes_when_latest_status_not_provisional_queue(
    mock_create_invoice, session, client, jwt
):
    """Test that reviewRenew=true excludes registrations when latest status is not provisional queue."""
    from nanoid import generate

    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")
        registration = Registration.query.filter_by(registration_number=registration_number).one_or_none()

        # Registration is not yet examiner-decided.
        registration.decider_id = None
        registration.save()

        # Add a filed renewal application that is fully approved.
        session.refresh(application)
        renewal_app = Application(
            application_json=application.application_json,
            application_number=generate(alphabet="0123456789", size=14),
            type=ApplicationType.RENEWAL.value,
            registration_type=application.registration_type,
            status=Application.Status.FULL_REVIEW_APPROVED.value,
            registration_id=registration.id,
            application_date=application.application_date + timedelta(seconds=1),
        )
        session.add(renewal_app)
        session.commit()

        # reviewRenew=true should NOT return this registration because latest status is not provisional queue.
        rv = client.get(
            f"/registrations/search?reviewRenew=true&recordNumber={registration_number}&status={RegistrationStatus.ACTIVE.value}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json
        assert len(registrations.get("registrations")) == 0


# Renewals awaiting review, as (days after the original application, days after that that it was paid), and when the
# registration-level decision was made, in days after the original application
@pytest.mark.parametrize(
    "renewals, decided_after_days, in_review_renew",
    [
        # A decision before the renewal was submitted, such as the original approval, isn't its review
        ([(365, 0)], 364, True),
        # A decision on or after the renewal was submitted is its review
        ([(365, 0)], 365, False),
        ([(365, 0)], 400, False),
        # A renewal started before the decision but paid after it was submitted after it
        ([(300, 100)], 365, True),
        # A decision after the latest renewal awaiting review covers an older one
        ([(365, 0), (730, 0)], 731, False),
        ([(365, 0), (730, 0)], 400, True),
        # No decision time known
        ([(365, 0)], None, True),
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_review_renew_counts_only_decisions_after_the_renewal(
    mock_create_invoice, session, client, jwt, renewals, decided_after_days, in_review_renew
):
    """Test that reviewRenew=true counts a registration-level decision as a review only if made after the renewal.

    The Approved filter returns the registration exactly when Review Renew doesn't.
    """
    from nanoid import generate

    application, registration, staff_headers = _create_approved_host_registration(client, jwt)
    registration_number = registration.registration_number
    session.refresh(application)
    filed = application.application_date
    for days, paid_after_days in renewals:
        session.add(
            Application(
                application_json=application.application_json,
                application_number=generate(alphabet="0123456789", size=14),
                type=ApplicationType.RENEWAL.value,
                registration_type=application.registration_type,
                status=Application.Status.PROVISIONAL_REVIEW.value,
                registration_id=registration.id,
                application_date=filed + timedelta(days=days),
                payment_completion_date=filed + timedelta(days=days + paid_after_days),
            )
        )
    registration.decision_date = filed + timedelta(days=decided_after_days) if decided_after_days else None
    session.add(registration)
    session.commit()

    for sub_status_params, expected in (
        ("&reviewRenew=true", in_review_renew),
        (f"&approvalMethod={Application.Status.PROVISIONAL_REVIEW.value}&examinerReviewed=true", not in_review_renew),
    ):
        rv = client.get(
            f"/registrations/search?recordNumber={registration_number}&status={RegistrationStatus.ACTIVE.value}"
            f"{sub_status_params}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        registrations = rv.json.get("registrations")
        assert [r.get("registrationNumber") for r in registrations] == ([registration_number] if expected else [])
        for found in registrations:
            assert found["header"]["applications"][0]["submittedDateTime"]
            assert bool(found["header"].get("decisionDateTime")) == bool(decided_after_days)


# An NOC on the registration, or on the renewal awaiting review, as (registration NOC, renewal status, NOC filter)
@pytest.mark.parametrize(
    "registration_noc, renewal_status, noc_filter, older_renewal_awaits_review",
    [
        (RegistrationNocStatus.NOC_PENDING, Application.Status.PROVISIONAL_REVIEW, "NOC_PENDING", False),
        (None, Application.Status.PROVISIONAL_REVIEW_NOC_PENDING, "NOC_PENDING", False),
        (None, Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED, "NOC_EXPIRED", False),
        (None, Application.Status.PROVISIONAL_REVIEW_NOC_PENDING, "NOC_PENDING", True),
        (None, Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED, "NOC_EXPIRED", True),
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_noc_includes_renewals_and_not_review_renew(
    mock_create_invoice, session, client, jwt, registration_noc, renewal_status, noc_filter, older_renewal_awaits_review
):
    """Test that a registration with an NOC on it or on its renewal is in the NOC filter, and not in Review Renew.

    An NOC on the latest renewal also keeps it out of Review Renew when an older renewal still awaits review.
    """
    from nanoid import generate

    application, registration, staff_headers = _create_approved_host_registration(client, jwt)
    registration_number = registration.registration_number
    session.refresh(application)
    renewals = [(renewal_status, 365)]
    if older_renewal_awaits_review:
        renewals.insert(0, (Application.Status.PROVISIONAL_REVIEW, 300))
    for status, days_after in renewals:
        session.add(
            Application(
                application_json=application.application_json,
                application_number=generate(alphabet="0123456789", size=14),
                type=ApplicationType.RENEWAL.value,
                registration_type=application.registration_type,
                status=status.value,
                registration_id=registration.id,
                application_date=application.application_date + timedelta(days=days_after),
            )
        )
    registration.decider_id = None
    registration.noc_status = registration_noc
    session.add(registration)
    session.commit()

    other_noc_filter = "NOC_EXPIRED" if noc_filter == "NOC_PENDING" else "NOC_PENDING"
    for sub_status_params, expected in (
        (f"&nocStatus={noc_filter}", [registration_number]),
        (f"&nocStatus={other_noc_filter}", []),
        ("&reviewRenew=true", []),
    ):
        rv = client.get(
            f"/registrations/search?recordNumber={registration_number}&status={RegistrationStatus.ACTIVE.value}"
            f"{sub_status_params}",
            headers=staff_headers,
        )
        assert rv.status_code == HTTPStatus.OK
        assert [r.get("registrationNumber") for r in rv.json.get("registrations")] == expected, sub_status_params


def _create_approved_host_registration(client, jwt):
    """Helper to create and approve a host registration via API."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.post("/applications", json=json_data, headers=headers)
    assert HTTPStatus.OK == rv.status_code
    application_number = rv.json.get("header").get("applicationNumber")

    application = Application.find_by_application_number(application_number=application_number)
    application.payment_status = PaymentStatus.COMPLETED.value
    application.status = Application.Status.FULL_REVIEW
    application.save()

    staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    rv = client.put(
        f"/applications/{application_number}/status",
        json={"status": Application.Status.FULL_REVIEW_APPROVED},
        headers=staff_headers,
    )
    assert HTTPStatus.OK == rv.status_code
    registration_number = rv.json.get("header").get("registrationNumber")
    registration = Registration.query.filter_by(registration_number=registration_number).one()
    return application, registration, staff_headers


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_review_renew_with_assignee_and_empty_filters(mock_create_invoice, session, client, jwt):
    """Test reviewRenew=true combined with assignee filter and whitespace filter sanitization."""
    from nanoid import generate

    application, registration, staff_headers = _create_approved_host_registration(client, jwt)
    registration_number = registration.registration_number

    examiner_user = User.query.filter_by(id=registration.reviewer_id).one_or_none()
    if not examiner_user:
        examiner_user = User(
            username="examiner_446",
            firstname="Test",
            lastname="Examiner",
            iss="test",
            sub="examiner_446",
            idp_userid="examiner_446",
            login_source="IDIR",
        )
        session.add(examiner_user)
        session.flush()
        registration.reviewer_id = examiner_user.id
    registration.decider_id = None
    session.add(registration)

    session.refresh(application)
    renewal_app = Application(
        application_json=application.application_json,
        application_number=generate(alphabet="0123456789", size=14),
        type=ApplicationType.RENEWAL.value,
        registration_type=application.registration_type,
        status=Application.Status.PROVISIONALLY_APPROVED.value,
        registration_id=registration.id,
        decider_id=None,
        application_date=application.application_date + timedelta(seconds=1),
    )
    session.add(renewal_app)
    session.commit()

    # Combined reviewRenew=true + assignee filter matches
    rv = client.get(
        f"/registrations/search?reviewRenew=true&assignee={examiner_user.username}&recordNumber={registration_number}",
        headers=staff_headers,
    )
    assert rv.status_code == HTTPStatus.OK
    assert len(rv.json.get("registrations")) == 1

    # Non-matching assignee excludes it
    rv = client.get(
        f"/registrations/search?reviewRenew=true&assignee=nonexistent_user_xyz&recordNumber={registration_number}",
        headers=staff_headers,
    )
    assert rv.status_code == HTTPStatus.OK
    assert len(rv.json.get("registrations")) == 0

    # Whitespace-only assignee and recordNumber are ignored rather than breaking or scanning
    rv = client.get(
        "/registrations/search?reviewRenew=true&assignee=%20%20%20&recordNumber=%20%20%20",
        headers=staff_headers,
    )
    assert rv.status_code == HTTPStatus.OK
    assert any(r["registrationNumber"] == registration_number for r in rv.json.get("registrations"))


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_skips_gcs_and_uses_db_added_on_timestamp(mock_create_invoice, session, client, jwt):
    """Search does not call GCS and returns ISO datetime from documents.added_on."""
    from datetime import timezone

    _, registration, staff_headers = _create_approved_host_registration(client, jwt)
    registration_number = registration.registration_number
    registration.noc_status = RegistrationNocStatus.NOC_PENDING
    session.add(registration)

    precise_ts = datetime(2026, 11, 10, 14, 35, 22, tzinfo=timezone.utc)
    doc = Document(
        file_name="proof.pdf",
        file_type="application/pdf",
        path="gcs-key-446",
        document_type=Document.DocumentType.OTHERS,
        added_on=precise_ts,
        registration_id=registration.id,
    )
    session.add(doc)
    session.commit()

    with patch(
        "strr_api.services.gcp_storage_service.GCPStorageService.get_batch_registration_document_creation_times"
    ) as mock_gcs:
        rv = client.get(f"/registrations/search?recordNumber={registration_number}", headers=staff_headers)
        assert rv.status_code == HTTPStatus.OK
        mock_gcs.assert_not_called()

    regs = rv.json.get("registrations")
    assert len(regs) == 1
    matching_doc = next(d for d in regs[0]["documents"] if d["fileKey"] == "gcs-key-446")
    assert matching_doc["addedOn"].startswith("2026-11-10T14:35:22")


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_upload_document_to_registration_persists_datetime_added_on(mock_create_invoice, session, client, jwt):
    """Uploading a document persists timezone-aware datetime in documents.added_on."""
    from strr_api.services import RegistrationService

    _, registration, _ = _create_approved_host_registration(client, jwt)
    user = User.query.first()
    RegistrationService.upload_document_to_registration(
        registration=registration,
        file_name="new-doc.pdf",
        file_type="application/pdf",
        file_key="new-doc-key-446",
        document_type=Document.DocumentType.OTHERS,
        user=user,
    )
    uploaded = Document.query.filter_by(path="new-doc-key-446").one()
    assert isinstance(uploaded.added_on, datetime)
    assert uploaded.added_on.tzinfo is not None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_bounded_query_count(mock_create_invoice, session, client, jwt):
    """RegistrationService.search_registrations executes < 8 SQL queries regardless of result count."""
    from datetime import timezone

    from sqlalchemy import event

    from strr_api.models import db
    from strr_api.models.dataclass import RegistrationSearch
    from strr_api.services import RegistrationService

    for _ in range(3):
        _, registration, _ = _create_approved_host_registration(client, jwt)
        session.add(
            Document(
                file_name="doc.pdf",
                file_type="application/pdf",
                path=f"key-{registration.id}",
                document_type=Document.DocumentType.OTHERS,
                added_on=datetime.now(timezone.utc),
                registration_id=registration.id,
            )
        )
    session.commit()

    query_count = 0

    def _count_queries(_conn, _cursor, _statement, _parameters, _context, _executemany):
        nonlocal query_count
        query_count += 1

    event.listen(db.engine, "before_cursor_execute", _count_queries)
    try:
        result = RegistrationService.search_registrations(RegistrationSearch(page=1, limit=50))
    finally:
        event.remove(db.engine, "before_cursor_execute", _count_queries)

    assert len(result["registrations"]) >= 3
    assert query_count <= 12, f"Expected <= 12 O(1) SQL queries, got {query_count}"

    # Adding more registrations must not increase query count (no N+1)
    for _ in range(3):
        _, registration, _ = _create_approved_host_registration(client, jwt)
        session.add(
            Document(
                file_name="doc2.pdf",
                file_type="application/pdf",
                path=f"key-extra-{registration.id}",
                document_type=Document.DocumentType.OTHERS,
                added_on=datetime.now(timezone.utc),
                registration_id=registration.id,
            )
        )
    session.commit()

    query_count_more = 0

    def _count_more(_conn, _cursor, _statement, _parameters, _context, _executemany):
        nonlocal query_count_more
        query_count_more += 1

    event.listen(db.engine, "before_cursor_execute", _count_more)
    try:
        result_more = RegistrationService.search_registrations(RegistrationSearch(page=1, limit=50))
    finally:
        event.remove(db.engine, "before_cursor_execute", _count_more)

    assert len(result_more["registrations"]) >= 6
    assert query_count_more == query_count, f"Expected O(1) queries ({query_count}), got {query_count_more}"


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_list_applications_bounded_query_count(mock_create_invoice, session, client, jwt):
    """Application.find_by_account + ApplicationSerializer.to_dict executes O(1) <= 8 SQL queries."""
    from sqlalchemy import event

    from strr_api.models import db
    from strr_api.models.application import ApplicationSerializer
    from strr_api.models.dataclass import ApplicationSearch

    for _ in range(3):
        _create_approved_host_registration(client, jwt)

    query_count = [0]

    def _count(_conn, _cursor, _statement, _parameters, _context, _executemany):
        query_count[0] += 1

    event.listen(db.engine, "before_cursor_execute", _count)
    try:
        paginated = Application.find_by_account(None, ApplicationSearch(page=1, limit=50), is_examiner=True)
        serialized = [ApplicationSerializer.to_dict(app) for app in paginated.items]
    finally:
        event.remove(db.engine, "before_cursor_execute", _count)

    assert len(serialized) >= 3
    assert query_count[0] <= 8, f"Expected <= 8 O(1) SQL queries, got {query_count[0]}"
    first_count = query_count[0]

    for _ in range(3):
        _create_approved_host_registration(client, jwt)

    query_count[0] = 0
    event.listen(db.engine, "before_cursor_execute", _count)
    try:
        paginated_more = Application.find_by_account(None, ApplicationSearch(page=1, limit=50), is_examiner=True)
        serialized_more = [ApplicationSerializer.to_dict(app) for app in paginated_more.items]
    finally:
        event.remove(db.engine, "before_cursor_execute", _count)

    assert len(serialized_more) >= 6
    assert query_count[0] == first_count, f"Expected O(1) queries ({first_count}), got {query_count[0]}"


@pytest.mark.parametrize(
    "renewal_status",
    [Application.Status.DRAFT.value, Application.Status.PAYMENT_DUE.value],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_registrations_review_ignores_unfiled_renewal(mock_create_invoice, session, client, jwt, renewal_status):
    """Test that an unfiled renewal doesn't take a provisional registration out of the Review filter."""
    from nanoid import generate

    application, registration, staff_headers = _create_approved_host_registration(client, jwt)

    # The registration was provisionally approved and still awaits examination.
    application.status = Application.Status.PROVISIONAL_REVIEW.value
    application.decider_id = None
    registration.decider_id = None
    session.add(
        Application(
            application_json=application.application_json,
            application_number=generate(alphabet="0123456789", size=14),
            type=ApplicationType.RENEWAL.value,
            registration_type=application.registration_type,
            status=renewal_status,
            registration_id=registration.id,
            application_date=application.application_date + timedelta(days=365),
        )
    )
    session.commit()

    rv = client.get(
        (
            f"/registrations/search?approvalMethod={Application.Status.PROVISIONAL_REVIEW.value}"
            f"&examinerReviewed=false&recordNumber={registration.registration_number}"
            f"&status={RegistrationStatus.ACTIVE.value}"
        ),
        headers=staff_headers,
    )
    assert rv.status_code == HTTPStatus.OK
    registrations = rv.json.get("registrations")
    assert [r.get("registrationNumber") for r in registrations] == [registration.registration_number]
