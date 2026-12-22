import copy
import json
import os
from datetime import datetime
from http import HTTPStatus
from unittest.mock import patch

import pytest

from strr_api.enums.enum import ChannelType, InteractionStatus, PaymentStatus, RegistrationStatus
from strr_api.models import Application, CustomerInteraction, Events, Registration
from strr_api.models.application import ApplicationSerializer
from strr_api.services import ApplicationService
from tests.shared_test_constants import ACCOUNT_ID, MOCK_INVOICE_RESPONSE, MOCK_PAYMENT_COMPLETED_RESPONSE
from tests.unit.utils.application_flow_helpers import (
    assign_examiner_and_full_review_approve,
    set_application_ready_for_examiner_review,
)
from tests.unit.utils.auth_helpers import PUBLIC_USER, STRR_EXAMINER, create_header, create_header_account

CREATE_HOST_REGISTRATION_REQUEST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/host_registration.json"
)
PROPERTY_MANAGER_INDIVIDUAL = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/property_manager_individual.json"
)
PROPERTY_MANAGER_BUSINESS = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/property_manager_business.json"
)
CREATE_HOST_REGISTRATION_MINIMUM_FIELDS_REQUEST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/host_registration_minimum.json"
)
CREATE_PLATFORM_REGISTRATION_REQUEST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/platform_registration.json"
)
CREATE_STRATA_HOTEL_REGISTRATION_REQUEST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/strata_hotel_registration.json"
)
CREATE_REGISTRATION_INDIVIDUAL_AS_COHOST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/business_and_individual_as_hosts.json"
)
CREATE_REGISTRATION_BUSINESS_AS_COHOST = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../mocks/json/business_and_business_as_hosts.json"
)

MOCK_DOCUMENT_UPLOAD = os.path.join(os.path.dirname(os.path.realpath(__file__)), "../../mocks/file/document_upload.pdf")


def _load_json(request_path):
    with open(request_path) as request_file:
        return json.load(request_file)


def test_standalone_supporting_document_upload_tags_metadata(client, jwt):
    headers = create_header_account(jwt, roles=[PUBLIC_USER], account_id=ACCOUNT_ID)

    with patch(
        "strr_api.services.gcp_storage_service.GCPStorageService.upload_registration_document",
        return_value="standalone-file-key",
    ) as mock_upload:
        with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
            data = {"file": (df, MOCK_DOCUMENT_UPLOAD)}
            rv = client.post("/documents", content_type="multipart/form-data", data=data, headers=headers)

    assert rv.status_code == HTTPStatus.CREATED
    assert rv.json["fileKey"] == "standalone-file-key"
    metadata = mock_upload.call_args.kwargs["metadata"]
    assert metadata["upload_source"] == "documents"
    assert metadata["account_id"] == str(ACCOUNT_ID)
    assert metadata["document_type"] == "OTHERS"
    assert metadata["upload_step"] == "standalone_supporting_document"
    assert metadata["uploaded_by"] == "test-user"
    assert metadata["uploaded_by_idp_userid"] == "123"


def test_application_document_upload_event_is_visible_to_applicant(session, client, jwt):
    headers = create_header_account(jwt, roles=[PUBLIC_USER], account_id=ACCOUNT_ID)
    headers["isDraft"] = True
    json_data = _load_json(CREATE_REGISTRATION_INDIVIDUAL_AS_COHOST)

    create_response = client.post("/applications", json=json_data, headers=headers)
    assert HTTPStatus.OK == create_response.status_code
    application_number = create_response.json["header"]["applicationNumber"]
    application = Application.find_by_application_number(application_number)

    with patch(
        "strr_api.services.gcp_storage_service.GCPStorageService.upload_registration_document",
        return_value="application-upload-file-key",
    ):
        with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
            data = {
                "file": (df, "supporting-doc.pdf"),
                "documentType": "OTHERS",
                "uploadStep": "application_supporting_document",
            }
            upload_response = client.put(
                f"/applications/{application_number}/documents",
                content_type="multipart/form-data",
                data=data,
                headers=headers,
            )

    assert HTTPStatus.OK == upload_response.status_code
    applicant_events = Events.fetch_application_events(application.id, applicant_visible_events_only=True)
    assert any(
        event.event_name == Events.EventName.APPLICATION_DOCUMENT_UPLOADED and event.visible_to_applicant is True
        for event in applicant_events
    )


def test_save_and_resume_applications(session, client, jwt):
    headers = create_header_account(jwt, roles=[PUBLIC_USER], account_id=ACCOUNT_ID)
    headers["isDraft"] = True
    json_data = _load_json(CREATE_REGISTRATION_INDIVIDUAL_AS_COHOST)

    rv = client.post("/applications", json=json_data, headers=headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    application_number = response_json.get("header").get("applicationNumber")

    Application.find_by_application_number(application_number)

    rv = client.put(f"/applications/{application_number}", json=json_data, headers=headers)
    assert HTTPStatus.OK == rv.status_code


def test_delete_draft_applications(session, client, jwt):
    headers = create_header_account(jwt, roles=[PUBLIC_USER], account_id=ACCOUNT_ID)
    headers["isDraft"] = True
    json_data = _load_json(CREATE_REGISTRATION_INDIVIDUAL_AS_COHOST)

    rv = client.post("/applications", json=json_data, headers=headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    application_number = response_json.get("header").get("applicationNumber")

    rv = client.delete(f"/applications/{application_number}", headers=headers)
    response_json = {}
    assert response_json == {}
    assert HTTPStatus.NO_CONTENT == rv.status_code


def test_staff_cannot_access_draft_applications(session, client, jwt):
    """Staff search omits DRAFT rows (``Application.search_applications`` when no account filter)."""
    headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    rv = client.get("/applications/search", headers=headers)
    assert HTTPStatus.OK == rv.status_code
    applications = rv.json
    draft = Application.Status.DRAFT.value
    for row in applications.get("applications", []):
        assert row.get("header", {}).get("status") != draft


@pytest.mark.parametrize(
    "request_json",
    [
        CREATE_HOST_REGISTRATION_REQUEST,
        PROPERTY_MANAGER_INDIVIDUAL,
        PROPERTY_MANAGER_BUSINESS,
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_create_host_registration_application(app, session, client, jwt, request_json):
    with open(request_json) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)

        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("hostStatus") == "Payment Due"
        assert response_json.get("header").get("examinerStatus") == "Payment Due"
        assert response_json.get("header").get("examinerActions") == []
        assert response_json.get("header").get("hostActions") == ApplicationSerializer.HOST_ACTIONS.get(
            Application.Status.PAYMENT_DUE
        )


def test_get_applications(session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.get("/applications", headers=headers)

    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    # TODO Load some test applications
    # assert len(response_json.get("applications")) == 4


def test_get_applications_by_registration_type(session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.get("/applications?registrationType=HOST", headers=headers)

    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    # TODO load applications to get
    # assert len(response_json.get("applications")) == 4

    rv = client.get("/applications?registrationType=PLATFORM", headers=headers)

    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    # TODO load applications to get
    # assert len(response_json.get("applications")) == 0


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_application_details(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)

        assert HTTPStatus.OK == rv.status_code
        application_number = rv.json.get("header").get("applicationNumber")

        rv = client.get(f"/applications/{application_number}", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert (response_json.get("header").get("applicationNumber")) == application_number

        rv = client.get(f"/applications/{application_number}")
        assert HTTPStatus.UNAUTHORIZED == rv.status_code

        rv = client.get(f"/applications/{application_number}1", headers=headers)
        assert HTTPStatus.NOT_FOUND == rv.status_code


def test_get_applications_invalid_account(session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = 456
    rv = client.get("/applications", headers=headers)

    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    assert len(response_json.get("applications")) == 0


def test_get_application_details_with_multiple_accounts(session, client, jwt):
    secondary_account = 456
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")

        with patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE):
            headers["Account-Id"] = ACCOUNT_ID
            rv = client.post("/applications", json=json_data, headers=headers)
            assert HTTPStatus.OK == rv.status_code
            print(rv.json)
            application_number = rv.json.get("header").get("applicationNumber")

        mock_invoice_response_2 = {
            "id": 123,
            "statusCode": "CREATED",
            "paymentAccount": {"accountId": secondary_account},
        }
        with patch("strr_api.services.strr_pay.create_invoice", return_value=mock_invoice_response_2):
            headers["Account-Id"] = secondary_account
            rv = client.post("/applications", json=json_data, headers=headers)
            assert HTTPStatus.OK == rv.status_code
            print(rv.json)
            application_number_2 = rv.json.get("header").get("applicationNumber")

        headers["Account-Id"] = ACCOUNT_ID
        rv = client.get(f"/applications/{application_number}", headers=headers)
        assert HTTPStatus.OK == rv.status_code

        rv = client.get(f"/applications/{application_number_2}", headers=headers)
        assert HTTPStatus.NOT_FOUND == rv.status_code

        headers["Account-Id"] = secondary_account
        rv = client.get(f"/applications/{application_number}", headers=headers)
        assert HTTPStatus.NOT_FOUND == rv.status_code

        rv = client.get(f"/applications/{application_number_2}", headers=headers)
        assert HTTPStatus.OK == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_create_application_with_minimum_fields(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_MINIMUM_FIELDS_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)

    assert HTTPStatus.OK == rv.status_code


def test_create_application_invalid_request(session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.post("/applications", json={}, headers=headers)
    assert HTTPStatus.BAD_REQUEST == rv.status_code
    response_json = rv.json
    assert response_json.get("message") == "Invalid request"
    assert response_json.get("details", [])[0].get("message") == "'registration' is a required property"


def test_get_application_ltsa_unauthorized(session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.get("/applications/1/ltsa", headers=headers)
    assert HTTPStatus.UNAUTHORIZED == rv.status_code


def test_get_application_ltsa_invalid_application(session, client, jwt):
    headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    rv = client.get("/applications/100/ltsa", headers=headers)
    assert HTTPStatus.NOT_FOUND == rv.status_code


def test_get_application_ltsa(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        application = Application(
            type="registration",
            application_json=json_data,
            application_number=Application.generate_unique_application_number(),
        )
        application.save()
        headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.get(f"/applications/{application.application_number}/ltsa", headers=headers)

        assert HTTPStatus.OK == rv.status_code


def test_get_application_auto_approval_unauthorized(session, client, jwt):
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.get("/applications/1/auto-approval-records", headers=headers)
    assert HTTPStatus.UNAUTHORIZED == rv.status_code


def test_get_application_auto_approval_invalid_application(session, client, jwt):
    headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    rv = client.get("/applications/100/auto-approval-records", headers=headers)
    assert HTTPStatus.NOT_FOUND == rv.status_code


def test_get_application_events_invalid_application(session, client, jwt):
    headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    rv = client.get("/applications/100/events", headers=headers)
    assert HTTPStatus.NOT_FOUND == rv.status_code


def test_get_application_auto_approval(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        application = Application(
            type="registration",
            application_json=json_data,
            application_number=Application.generate_unique_application_number(),
        )
        application.save()
        headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.get(f"/applications/{application.application_number}/auto-approval-records", headers=headers)

        assert HTTPStatus.OK == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_application_events_user(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        rv = client.get(f"/applications/{application_number}/events", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        events_response = rv.json
        assert events_response[0].get("eventName") == Events.EventName.APPLICATION_SUBMITTED
        assert events_response[0].get("eventType") == Events.EventType.APPLICATION


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_get_application_events_with_interaction_delivery(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")
        application = Application.find_by_application_number(application_number)

        interaction = CustomerInteraction(
            channel=ChannelType.EMAIL,
            status=InteractionStatus.DELIVERED,
            application_id=application.id,
            body_content="Renewal reminder",
            notify_reference="notify-ref-001",
            provider_reference="provider-ref-001",
            meta_data={
                "email_type": "HOST_RENEWAL_REMINDER",
                "notify_delivery": {
                    "updated_at": "2026-07-10T12:00:00+00:00",
                    "recipient_statuses": {
                        "notify-ref-001": {
                            "email_address": "karim.jazzar@gov.bc.ca",
                            "failure_reason": None,
                            "failure_type": None,
                            "notify_reference": "notify-ref-001",
                            "provider_reference": "provider-ref-001",
                            "request_date": "2026-06-09T22:23:11.634878",
                            "sent_date": "2026-06-09T22:23:11.714837",
                            "status": "SENT",
                        }
                    },
                },
            },
        )
        interaction.save()

        rv = client.get(
            f"/applications/{application_number}/events?include_interaction_delivery=true",
            headers=headers,
        )
        assert HTTPStatus.OK == rv.status_code
        events_response = rv.json
        delivery_event = next(
            (event for event in events_response if event.get("eventName") == "EMAIL_DELIVERED"),
            None,
        )
        assert delivery_event is not None
        assert delivery_event.get("eventType") == "APPLICATION"
        assert delivery_event.get("details") is None
        assert delivery_event.get("idir") is None
        assert delivery_event.get("structuredDetails", {}).get("interactionStatus") == "DELIVERED"
        assert delivery_event.get("structuredDetails", {}).get("recipientStatusUpdatedAt")
        recipient_statuses = delivery_event.get("structuredDetails", {}).get("recipientStatuses", [])
        assert isinstance(recipient_statuses, list)
        assert recipient_statuses[0].get("notify_reference") == "notify-ref-001"


def test_update_application_payment(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        with patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE):
            json_data = json.load(f)
            rv = client.post("/applications", json=json_data, headers=headers)
            response_json = rv.json
            application_number = response_json.get("header").get("applicationNumber")
        with patch(
            "strr_api.services.strr_pay.get_payment_details_by_invoice_id", return_value=MOCK_PAYMENT_COMPLETED_RESPONSE
        ):
            rv = client.put(f"/applications/{application_number}/payment-details", json={}, headers=headers)
            assert HTTPStatus.OK == rv.status_code
            response_json = rv.json
            assert response_json.get("header").get("status") == Application.Status.PAID
            assert response_json.get("header").get("hostStatus") == "Pending Approval"
            assert response_json.get("header").get("examinerStatus") == "Paid"
            assert response_json.get("header").get("examinerActions") == []
            assert response_json.get("header").get("hostActions") == []


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_reject_application(app, session, client, jwt):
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
        status_update_request = {"status": "DECLINED"}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED
        assert response_json.get("header").get("hostStatus") == "Declined"
        assert response_json.get("header").get("examinerStatus") == "Declined"
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("examinerActions") == ["SET_ASIDE"]
        assert response_json.get("header").get("hostActions") == []


@pytest.mark.parametrize(
    "request_json, isUnitOnPrincipalResidence",
    [
        (CREATE_HOST_REGISTRATION_REQUEST, True),
        (CREATE_HOST_REGISTRATION_REQUEST, False),
        (PROPERTY_MANAGER_INDIVIDUAL, True),
        (PROPERTY_MANAGER_INDIVIDUAL, False),
        (PROPERTY_MANAGER_BUSINESS, True),
        (PROPERTY_MANAGER_BUSINESS, False),
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_approve_host_registration_application(
    app, session, client, jwt, request_json, isUnitOnPrincipalResidence
):
    with open(request_json) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)

        if not isUnitOnPrincipalResidence:
            json_data["registration"]["unitDetails"]["isUnitOnPrincipalResidenceProperty"] = False
            del json_data["registration"]["unitDetails"]["hostResidence"]

        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        set_application_ready_for_examiner_review(application_number)
        response_json, _ = assign_examiner_and_full_review_approve(client, jwt, application_number)
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        assert response_json.get("header").get("hostStatus") == "Approved"
        assert response_json.get("header").get("examinerStatus") == "Approved – Examined"
        assert response_json.get("header").get("examinerActions") == ApplicationSerializer.EXAMINER_ACTIONS.get(
            Application.Status.FULL_REVIEW_APPROVED
        )
        assert response_json.get("header").get("hostActions") == []


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_approve_platform_registration_application(app, session, client, jwt):
    with open(CREATE_PLATFORM_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        set_application_ready_for_examiner_review(application_number)
        response_json, _ = assign_examiner_and_full_review_approve(client, jwt, application_number)
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        assert response_json.get("header").get("hostStatus") == "Approved"
        assert response_json.get("header").get("examinerStatus") == "Approved – Examined"
        assert response_json.get("header").get("examinerActions") == ApplicationSerializer.EXAMINER_ACTIONS.get(
            Application.Status.FULL_REVIEW_APPROVED
        )
        assert response_json.get("header").get("hostActions") == []


def test_create_platform_application_website_exceeds_max_length(session, client, jwt):
    """Submitting a platform application with brand website > 2048 chars returns HTTP 400."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    json_data = _load_json(CREATE_PLATFORM_REGISTRATION_REQUEST)
    prefix = "https://example.com/"
    json_data["registration"]["platformDetails"]["brands"][0]["website"] = prefix + "a" * (2049 - len(prefix))

    rv = client.post("/applications", json=json_data, headers=headers)
    assert rv.status_code == HTTPStatus.BAD_REQUEST


def test_post_and_delete_registration_documents(session, client, jwt):
    with patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE):
        headers = create_header(jwt, [PUBLIC_USER])
        headers["Account-Id"] = ACCOUNT_ID
        with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
            json_data = json.load(f)
            rv = client.post("/applications", json=json_data, headers=headers)
            response_json = rv.json
            application_number = response_json.get("header").get("applicationNumber")
            with patch(
                "strr_api.services.gcp_storage_service.GCPStorageService.upload_registration_document",
                return_value="Test Key",
            ) as mock_upload:
                with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                    data = {"file": (df, MOCK_DOCUMENT_UPLOAD), "documentType": "BC_DRIVERS_LICENSE"}
                    rv = client.post(
                        f"/applications/{application_number}/documents",
                        content_type="multipart/form-data",
                        data=data,
                        headers=headers,
                    )

                    assert rv.status_code == HTTPStatus.CREATED
                    fileKey = rv.json.get("fileKey")
                    assert fileKey == "Test Key"
                    metadata = mock_upload.call_args.kwargs["metadata"]
                    assert metadata["upload_source"] == "application"
                    assert metadata["account_id"] == str(ACCOUNT_ID)
                    assert metadata["entity_id"] == Application.find_by_application_number(application_number).id
                    assert metadata["application_number"] == application_number
                    assert metadata["document_type"] == "BC_DRIVERS_LICENSE"
                    assert metadata["upload_step"] == "application_supporting_document"
                    assert metadata["uploaded_by"] == "test-user"
                    assert metadata["uploaded_by_idp_userid"] == "123"
                    with patch(
                        "strr_api.services.gcp_storage_service.GCPStorageService.delete_registration_document",
                        return_value="Test Key",
                    ):
                        rv = client.delete(f"/applications/{application_number}/documents/{fileKey}", headers=headers)
                        assert rv.status_code == HTTPStatus.NO_CONTENT


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_put_application_documents_includes_added_on(mock_invoice, session, client, jwt):
    """PUT /applications/<id>/documents sets addedOn (and uploadDate) on the appended document."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        with patch(
            "strr_api.services.gcp_storage_service.GCPStorageService.upload_registration_document",
            return_value="put-doc-file-key-456",
        ) as mock_upload:
            with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
                data = {
                    "file": (df, MOCK_DOCUMENT_UPLOAD),
                    "documentType": "BC_DRIVERS_LICENSE",
                    "uploadStep": "step1",
                    "uploadDate": "2025-06-01T12:00:00",
                }
                rv = client.put(
                    f"/applications/{application_number}/documents",
                    content_type="multipart/form-data",
                    data=data,
                    headers=headers,
                )
                assert rv.status_code == HTTPStatus.OK
        assert mock_upload.call_args.kwargs["metadata"] == {
            "upload_source": "application",
            "entity_id": Application.find_by_application_number(application_number).id,
            "application_number": application_number,
            "document_type": "BC_DRIVERS_LICENSE",
            "upload_step": "step1",
        }
        response_json = rv.json
        docs = response_json.get("registration", {}).get("documents", [])
        doc_uploaded = next((d for d in docs if d.get("fileKey") == "put-doc-file-key-456"), None)
        assert doc_uploaded is not None
        assert doc_uploaded.get("addedOn") is not None

        application = Application.find_by_application_number(application_number)
        upload_events = Events.fetch_application_events(application.id, applicant_visible_events_only=False)
        matching_events = [
            event for event in upload_events if event.event_name == Events.EventName.APPLICATION_DOCUMENT_UPLOADED
        ]
        assert len(matching_events) == 1
        assert matching_events[0].details.startswith("Document uploaded: ")
        assert matching_events[0].details.endswith("document_upload.pdf")
        assert matching_events[0].user_id == application.submitter_id
        assert doc_uploaded.get("uploadDate") is not None

        rv = client.get(f"/applications/{application_number}", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        response_json = rv.json
        docs = response_json.get("registration", {}).get("documents", [])
        doc_uploaded = next((d for d in docs if d.get("fileKey") == "put-doc-file-key-456"), None)
        assert doc_uploaded is not None
        assert doc_uploaded.get("addedOn") is not None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_put_application_documents_rejected_when_registered(mock_invoice, session, client, jwt):
    """PUT /applications/<id>/documents returns 400 when application has registration_id."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        application_number = rv.json.get("header").get("applicationNumber")
        app = Application.find_by_application_number(application_number)
        reg = Registration(
            user_id=app.submitter_id,
            sbc_account_id=ACCOUNT_ID,
            status=RegistrationStatus.ACTIVE,
            registration_number="REG123456",
            start_date=datetime.now(),
            expiry_date=datetime.now(),
            registration_type=Registration.RegistrationType.HOST,
            registration_json={},
        )
        reg.save()
        app.registration_id = reg.id
        app.save()

        with open(MOCK_DOCUMENT_UPLOAD, "rb") as df:
            data = {"file": (df, MOCK_DOCUMENT_UPLOAD), "documentType": "BC_DRIVERS_LICENSE"}
            rv = client.put(
                f"/applications/{application_number}/documents",
                content_type="multipart/form-data",
                data=data,
                headers=headers,
            )
            assert rv.status_code == HTTPStatus.BAD_REQUEST
            assert "linked to a registration" in rv.json.get("message", "")


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_application_serializer_added_on_from_upload_date(mock_invoice, session, client, jwt):
    """ApplicationSerializer.to_dict sets addedOn from stored uploadDate when no registration."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        json_data.setdefault("registration", {})["documents"] = [
            {
                "fileKey": "stored-doc-key",
                "fileName": "stored.pdf",
                "fileType": "application/pdf",
                "documentType": "BC_DRIVERS_LICENSE",
                "uploadDate": "2025-01-15T14:30:00",
            }
        ]
        rv = client.post("/applications", json=json_data, headers=headers)
        assert rv.status_code == HTTPStatus.OK
        application_number = rv.json.get("header").get("applicationNumber")

    application = Application.find_by_application_number(application_number=application_number)
    app_dict = ApplicationSerializer.to_dict(application)
    docs = app_dict.get("registration", {}).get("documents", [])
    doc_stored = next((d for d in docs if d.get("fileKey") == "stored-doc-key"), None)
    assert doc_stored is not None
    assert doc_stored.get("addedOn") == "2025-01-15T14:30:00"


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
@patch("strr_api.services.gcp_storage_service.GCPStorageService.get_registration_document_creation_time")
def test_application_serialize_gcp_fallback_for_missing_added_on(
    mock_gcp_creation_time, mock_invoice, session, client, jwt
):
    """enrich_document_added_on_from_gcp (used only for GET single application) uses GCP when doc has no addedOn."""
    mock_gcp_creation_time.return_value = "2025-02-01T10:00:00Z"
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        json_data.setdefault("registration", {})["documents"] = [
            {
                "fileKey": "gcp-fallback-key",
                "fileName": "no-date.pdf",
                "fileType": "application/pdf",
                "documentType": "BC_DRIVERS_LICENSE",
            }
        ]
        rv = client.post("/applications", json=json_data, headers=headers)
        assert rv.status_code == HTTPStatus.OK
        application_number = rv.json.get("header").get("applicationNumber")

    application = Application.find_by_application_number(application_number=application_number)
    app_dict = ApplicationService.serialize(application)
    ApplicationService.enrich_document_added_on_from_gcp(app_dict)
    docs = app_dict.get("registration", {}).get("documents", [])
    doc_no_date = next((d for d in docs if d.get("fileKey") == "gcp-fallback-key"), None)
    assert doc_no_date is not None
    assert doc_no_date.get("addedOn") == "2025-02-01T10:00:00Z"
    mock_gcp_creation_time.assert_called_once_with("gcp-fallback-key")


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_search_applications(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_MINIMUM_FIELDS_REQUEST) as f:
        json_data = json.load(f)
        json_data["registration"]["unitAddress"]["address"] = "12144 GREENWELL ST MAPLE RIDGE"
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code

        headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.get("/applications/search?text=12177 GREENWELL ST", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        applications = rv.json
        assert len(applications.get("applications")) == 0

        rv = client.get("/applications/search?text=12144 GREENWELL", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        applications = rv.json
        assert len(applications.get("applications")) == 1

        # localGov filter: empty value does not filter
        rv = client.get("/applications/search?text=12144 GREENWELL&localGov=", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        assert len(rv.json.get("applications")) == 1

        # localGov filter: substring with no matching organizationNm returns 0
        rv = client.get("/applications/search?text=12144 GREENWELL&localGov=Maple", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        assert len(rv.json.get("applications")) == 0


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_create_platform_registration_application(session, client, jwt):
    with open(CREATE_PLATFORM_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)

    assert HTTPStatus.OK == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_actions_for_application_in_full_review(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.status = Application.Status.FULL_REVIEW
        application.save()

        rv = client.get(f"/applications/{application_number}", headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW
        assert response_json.get("header").get("hostStatus") == "Pending Approval"
        assert response_json.get("header").get("examinerStatus") == "Full Examination"
        assert response_json.get("header").get("examinerActions") == ApplicationSerializer.EXAMINER_ACTIONS.get(
            Application.Status.FULL_REVIEW
        )
        assert response_json.get("header").get("hostActions") == []


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_create_strata_hotel_registration_application(session, client, jwt):
    with open(CREATE_STRATA_HOTEL_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)

    assert HTTPStatus.OK == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_create_strata_hotel_registration_application_bad_request(session, client, jwt):
    with open(CREATE_STRATA_HOTEL_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        del json_data["registration"]["strataHotelRepresentatives"]
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)

    assert HTTPStatus.BAD_REQUEST == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_create_registration_application_with_business_as_a_host(session, client, jwt):
    with open(CREATE_REGISTRATION_INDIVIDUAL_AS_COHOST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)

    assert HTTPStatus.OK == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_approve_registration_application_with_business_as_a_host(app, session, client, jwt):
    with open(CREATE_REGISTRATION_INDIVIDUAL_AS_COHOST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)

        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        set_application_ready_for_examiner_review(application_number)
        response_json, _ = assign_examiner_and_full_review_approve(client, jwt, application_number)
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        assert response_json.get("header").get("hostStatus") == "Approved"
        assert response_json.get("header").get("examinerStatus") == "Approved – Examined"
        assert response_json.get("header").get("examinerActions") == ApplicationSerializer.EXAMINER_ACTIONS.get(
            Application.Status.FULL_REVIEW_APPROVED
        )
        assert response_json.get("header").get("hostActions") == []


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_approve_strata_hotel_registration_application(app, session, client, jwt):
    with open(CREATE_STRATA_HOTEL_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        set_application_ready_for_examiner_review(application_number)
        response_json, _ = assign_examiner_and_full_review_approve(client, jwt, application_number)
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None
        assert response_json.get("header").get("registrationNumber").startswith("ST")
        assert response_json.get("header").get("hostStatus") == "Approved"
        assert response_json.get("header").get("examinerStatus") == "Approved – Examined"
        assert response_json.get("header").get("examinerActions") == ApplicationSerializer.EXAMINER_ACTIONS.get(
            Application.Status.FULL_REVIEW_APPROVED
        )
        assert response_json.get("header").get("hostActions") == []


@patch("strr_api.services.strr_pay.create_invoice", return_value=None)
def test_create_application_invoice_failure(session, client, jwt):
    with open(CREATE_STRATA_HOTEL_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)

    assert HTTPStatus.PAYMENT_REQUIRED == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_save_and_resume_failed_for_paid_applications(session, client, jwt):
    with open(CREATE_REGISTRATION_INDIVIDUAL_AS_COHOST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)

        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        rv = client.put(f"/applications/{application_number}", json=json_data, headers=headers)
        assert HTTPStatus.BAD_REQUEST == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_create_business_as_cohost_registration(app, session, client, jwt):
    with open(CREATE_REGISTRATION_BUSINESS_AS_COHOST) as f:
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
        assert response_json.get("header").get("hostStatus") == "Approved"
        assert response_json.get("header").get("examinerStatus") == "Approved – Examined"
        assert response_json.get("header").get("examinerActions") == ApplicationSerializer.EXAMINER_ACTIONS.get(
            Application.Status.FULL_REVIEW_APPROVED
        )
        assert response_json.get("header").get("hostActions") == []


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_delete_payment_pending_applications(session, client, jwt):
    with open(CREATE_REGISTRATION_INDIVIDUAL_AS_COHOST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)

        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        rv = client.delete(f"/applications/{application_number}", headers=headers)
        response_json = rv.json
        print(response_json)
        assert HTTPStatus.BAD_REQUEST == rv.status_code
        assert response_json["message"] == "Application in the current status cannot be deleted."


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_update_application_str_address(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

    staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    invalid_address = {"unitAddress": {}}
    rv = client.patch(f"/applications/{application_number}/str-address", json=invalid_address, headers=staff_headers)
    assert HTTPStatus.BAD_REQUEST == rv.status_code

    updated_address = {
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
    rv = client.patch(f"/applications/{application_number}/str-address", json=updated_address, headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    assert response_json.get("registration").get("unitAddress").get("streetNumber") == "66211"
    assert response_json.get("registration").get("unitAddress").get("streetName") == "COTTONWOOD DR"
    assert response_json.get("registration").get("unitAddress").get("unitNumber") == "1"

    non_existent_app_number = "test1234567890"
    rv = client.patch(
        f"/applications/{non_existent_app_number}/str-address", json=updated_address, headers=staff_headers
    )
    assert HTTPStatus.NOT_FOUND == rv.status_code

    with open(CREATE_PLATFORM_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        platform_app_number = rv.json.get("header").get("applicationNumber")
    rv = client.patch(f"/applications/{platform_app_number}/str-address", json=updated_address, headers=staff_headers)
    assert HTTPStatus.BAD_REQUEST == rv.status_code

    public_headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    public_headers["Account-Id"] = ACCOUNT_ID
    rv = client.patch(f"/applications/{application_number}/str-address", json=updated_address, headers=public_headers)
    assert HTTPStatus.UNAUTHORIZED == rv.status_code


@patch("strr_api.services.strr_pay.create_invoice")
@patch("strr_api.services.email_service.EmailService.send_notice_of_consideration_for_application")
def test_examiner_send_notice_of_consideration(mock_noc, mock_invoice, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        mock_invoice.return_value = MOCK_INVOICE_RESPONSE
        mock_noc.return_value = {}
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
        status_update_request = {"content": "Test"}
        rv = client.post(
            f"/applications/{application_number}/notice-of-consideration",
            json=status_update_request,
            headers=staff_headers,
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.NOC_PENDING
        assert response_json.get("header").get("hostStatus") == "Notice of Consideration"
        assert response_json.get("header").get("examinerStatus") == "NOC - Pending"
        assert response_json.get("header").get("examinerActions") == ["APPROVE", "REJECT", "WITHDRAW"]
        assert response_json.get("header").get("hostActions") == []
        assert response_json.get("header").get("nocStartDate") is not None
        assert response_json.get("header").get("nocEndDate") is not None
        assert response_json.get("header").get("nocSentDate") is not None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_filter_record_number_application(app, session, client, jwt):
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

        # Test filter by application number
        rv = client.get(f"/applications?recordNumber={application_number}", headers=headers)
        response_json = rv.json
        assert rv.status_code == 200
        assert len(response_json.get("applications")) == 1
        assert response_json.get("applications")[0].get("header").get("applicationNumber") == application_number

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": Application.Status.FULL_REVIEW_APPROVED}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        registration_number = response_json.get("header").get("registrationNumber")
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED

        # Test filter by registration number
        rv = client.get(f"/applications?recordNumber={registration_number}", headers=headers)
        response_json = rv.json
        assert rv.status_code == 200
        assert len(response_json.get("applications")) == 1
        assert response_json.get("applications")[0]["header"]["applicationNumber"] == application_number
        assert response_json.get("applications")[0]["header"]["registrationNumber"] == registration_number

        # Test filter by registration status
        rv = client.get(f"/applications?registrationStatus={RegistrationStatus.ACTIVE.value}", headers=headers)
        response_json = rv.json
        assert rv.status_code == 200
        applications = response_json.get("applications")
        for application in applications:
            assert application["header"]["registrationStatus"] == RegistrationStatus.ACTIVE.value

        # Test filter by invalid record number
        rv = client.get("/applications?recordNumber=321123", headers=headers)
        response_json = rv.json
        assert rv.status_code == 200
        assert len(response_json.get("applications")) == 0

        # Test applicationsOnly excludes approved registration applications (keeps renewals)
        rv = client.get(
            f"/applications?recordNumber={registration_number}&applicationsOnly=true",
            headers=staff_headers,
        )
        response_json = rv.json
        assert rv.status_code == 200
        assert len(response_json.get("applications")) == 0  # Approved reg excluded when applicationsOnly=true


def test_examiner_multi_select_filters(session, client, jwt):
    staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")

    rv = client.get("/applications?registrationType=HOST&registrationType=PLATFORM", headers=staff_headers)
    response_json = rv.json
    assert rv.status_code == 200
    applications = response_json.get("applications")
    for application in applications:
        assert application["registration"]["registrationType"] in ["HOST", "PLATFORM"]

    rv = client.get(
        f"/applications?registrationStatus={RegistrationStatus.ACTIVE.value}&"
        + f"registrationStatus={RegistrationStatus.EXPIRED.value}",
        headers=staff_headers,
    )
    response_json = rv.json
    assert rv.status_code == 200
    applications = response_json.get("applications")
    for application in applications:
        assert application["header"]["registrationStatus"] in [
            RegistrationStatus.ACTIVE.value,
            RegistrationStatus.EXPIRED.value,
        ]

    rv = client.get(
        f"/applications?status={Application.Status.FULL_REVIEW_APPROVED},{Application.Status.DECLINED}",
        headers=staff_headers,
    )
    response_json = rv.json
    assert rv.status_code == 200
    applications = response_json.get("applications")
    for application in applications:
        assert application["header"]["status"] in [Application.Status.FULL_REVIEW_APPROVED, Application.Status.DECLINED]

    rv = client.get(
        "/applications?registrationType=HOST&registrationType=PLATFORM&registrationType=STRATA_HOTEL&"
        + f"status={Application.Status.FULL_REVIEW_APPROVED}&status={Application.Status.DECLINED}&"
        + f"registrationStatus={RegistrationStatus.ACTIVE.value}&registrationStatus={RegistrationStatus.EXPIRED.value}",
        headers=staff_headers,
    )
    response_json = rv.json
    assert rv.status_code == 200
    applications = response_json.get("applications")
    for application in applications:
        assert application["header"]["status"] in [Application.Status.FULL_REVIEW_APPROVED, Application.Status.DECLINED]
        assert application["header"]["registrationStatus"] in [
            RegistrationStatus.ACTIVE.value,
            RegistrationStatus.EXPIRED.value,
        ]
        assert application["registration"]["registrationType"] in ["HOST", "PLATFORM", "STRATA_HOTEL"]


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_assign_and_unassign_application(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code
        application_number = rv.json.get("header").get("applicationNumber")
        application = Application.find_by_application_number(application_number=application_number)
        application.status = Application.Status.PAYMENT_DUE
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.BAD_REQUEST == rv.status_code

        rv = client.put(f"/applications/{application_number}/unassign", headers=staff_headers)
        assert HTTPStatus.BAD_REQUEST == rv.status_code

        application = Application.find_by_application_number(application_number=application_number)
        application.status = Application.Status.FULL_REVIEW
        application.save()

        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        assert rv.json.get("header").get("assignee") != {}
        assert rv.json.get("header").get("assignee").get("username") is not None

        # Unassign application
        rv = client.put(f"/applications/{application_number}/unassign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        assert rv.json.get("header").get("assignee") == {}


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_requirements_filter(session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        json_data = json.load(f)
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID

        bl_json_data = copy.deepcopy(json_data)
        bl_json_data["registration"]["strRequirements"]["isBusinessLicenceRequired"] = True
        rv = client.post("/applications", json=bl_json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code

        prohibited_json_data = copy.deepcopy(json_data)
        prohibited_json_data["registration"]["strRequirements"]["isStrProhibited"] = True
        rv = client.post("/applications", json=prohibited_json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code

        exempt_json_data = copy.deepcopy(json_data)
        exempt_json_data["registration"]["strRequirements"]["isStraaExempt"] = True
        exempt_json_data["registration"]["strRequirements"]["isBusinessLicenceRequired"] = False
        exempt_json_data["registration"]["strRequirements"]["isPrincipalResidenceRequired"] = False
        exempt_json_data["registration"]["strRequirements"]["isStrProhibited"] = False
        rv = client.post("/applications", json=exempt_json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code

    staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
    rv = client.get("/applications?requirement=PR", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    applications = response_json["applications"]
    for application in applications:
        assert application["registration"]["strRequirements"]["isPrincipalResidenceRequired"] is True

    rv = client.get("/applications?requirement=BL", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    applications = response_json["applications"]
    for application in applications:
        assert application["registration"]["strRequirements"]["isBusinessLicenceRequired"] is True

    rv = client.get("/applications?requirement=PROHIBITED", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    applications = response_json["applications"]
    for application in applications:
        assert application["registration"]["strRequirements"]["isStrProhibited"] is True

    rv = client.get("/applications?requirement=NO_REQ", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    applications = response_json["applications"]
    for application in applications:
        assert application["registration"]["strRequirements"]["isStraaExempt"] is True or (
            application["registration"]["strRequirements"]["isBusinessLicenceRequired"] is False
            and application["registration"]["strRequirements"]["isPrincipalResidenceRequired"] is False
        )

    # BL+PR selected: returns BL-only, PR-only, or BL+PR (BL true or PR true)
    rv = client.get("/applications?requirement=PR&requirement=BL", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    applications = response_json["applications"]
    for application in applications:
        bl_ = application["registration"]["strRequirements"]["isBusinessLicenceRequired"]
        pr_ = application["registration"]["strRequirements"]["isPrincipalResidenceRequired"]
        assert bl_ is True or pr_ is True

    rv = client.get("/applications?requirement=PR_EXEMPT_FRACTIONAL_OWNERSHIP", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    applications = response_json["applications"]
    for application in applications:
        assert application["registration"]["unitDetails"]["prExemptReason"] == "FRACTIONAL_OWNERSHIP"

    rv = client.get("/applications?requirement=PLATFORM_MAJOR", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    applications = response_json["applications"]
    for application in applications:
        assert application["registration"]["platformDetails"]["listingSize"] == "THOUSAND_AND_ABOVE"

    rv = client.get("/applications?requirement=STRATA_NO_PR", headers=staff_headers)
    assert HTTPStatus.OK == rv.status_code
    response_json = rv.json
    applications = response_json["applications"]
    for application in applications:
        assert application["registration"]["strataHotelDetails"]["category"] == "MULTI_UNIT_NON_PR"


@patch("strr_api.services.strr_pay.create_invoice")
@patch("strr_api.services.email_service.EmailService.send_notice_of_consideration_for_application")
def test_send_notice_of_consideration_for_provisional_review(mock_noc, mock_invoice, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        mock_invoice.return_value = MOCK_INVOICE_RESPONSE
        mock_noc.return_value = {}
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        response_json = rv.json
        application_number = response_json.get("header").get("applicationNumber")

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.PROVISIONAL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"content": "Test"}
        rv = client.post(
            f"/applications/{application_number}/notice-of-consideration",
            json=status_update_request,
            headers=staff_headers,
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.PROVISIONAL_REVIEW_NOC_PENDING
        assert response_json.get("header").get("hostStatus") == "Notice of Consideration"
        assert response_json.get("header").get("examinerStatus") == "NOC - Pending"
        assert response_json.get("header").get("examinerActions") == [
            "PROVISIONAL_APPROVE",
            "REJECT",
            "WITHDRAW",
        ]
        assert response_json.get("header").get("hostActions") == []
        assert response_json.get("header").get("nocStartDate") is not None
        assert response_json.get("header").get("nocEndDate") is not None
        assert response_json.get("header").get("nocSentDate") is not None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_decline_application_registration_provisional_review(app, session, client, jwt):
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

        application = Application.find_by_application_number(application_number=application_number)
        assert application.status == Application.Status.FULL_REVIEW_APPROVED
        assert application.registration.status == RegistrationStatus.ACTIVE
        application.status = Application.Status.PROVISIONAL_REVIEW_NOC_PENDING
        application.save()

        status_update_request = {"status": Application.Status.PROVISIONALLY_DECLINED, "decision": "WITHDRAW"}
        with patch("strr_api.services.email_service.EmailService.send_application_status_update_email") as mock_email:
            rv = client.put(
                f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers
            )
            mock_email.assert_not_called()
        assert HTTPStatus.OK == rv.status_code

        application = Application.find_by_application_number(application_number=application_number)
        assert application.status == Application.Status.PROVISIONALLY_DECLINED
        assert application.registration.status == RegistrationStatus.CANCELLED


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_approve_application_persists_conditions(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        application_number = rv.json["header"]["applicationNumber"]

        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        status_update_request = {
            "status": Application.Status.FULL_REVIEW_APPROVED,
            "conditionsOfApproval": {
                "predefinedConditions": ["principalResidence"],
                "customConditions": ["Keep records available"],
                "minBookingDays": 14,
            },
        }
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        application = Application.find_by_application_number(application_number=application_number)
        approval_conditions = application.registration.conditionsOfApproval
        assert approval_conditions.preapproved_conditions == ["principalResidence"]
        assert approval_conditions.custom_conditions == ["Keep records available"]
        assert approval_conditions.minBookingDays == 14

        application.status = Application.Status.PROVISIONAL_REVIEW
        application.save()
        rv = client.put(
            f"/applications/{application_number}/status",
            json={"status": Application.Status.PROVISIONALLY_APPROVED},
            headers=staff_headers,
        )
        assert HTTPStatus.OK == rv.status_code

        application = Application.find_by_application_number(application_number=application_number)
        approval_conditions = application.registration.conditionsOfApproval
        assert approval_conditions.preapproved_conditions == ["principalResidence"]
        assert approval_conditions.custom_conditions == ["Keep records available"]
        assert approval_conditions.minBookingDays == 14


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_provisional_approve_application_persists_conditions(app, session, client, jwt):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json.load(f), headers=headers)
        application_number = rv.json["header"]["applicationNumber"]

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

        application = Application.find_by_application_number(application_number=application_number)
        application.status = Application.Status.PROVISIONAL_REVIEW
        application.save()

        status_update_request = {
            "status": Application.Status.PROVISIONALLY_APPROVED,
            "conditionsOfApproval": {
                "predefinedConditions": ["principalResidence"],
                "customConditions": ["Keep records available"],
                "minBookingDays": 14,
            },
        }
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        application = Application.find_by_application_number(application_number=application_number)
        approval_conditions = application.registration.conditionsOfApproval
        assert approval_conditions.preapproved_conditions == ["principalResidence"]
        assert approval_conditions.custom_conditions == ["Keep records available"]
        assert approval_conditions.minBookingDays == 14


@pytest.mark.parametrize(
    "conditions_of_approval",
    [
        "invalid",
        {"predefinedConditions": ["unknownCondition"]},
        {"predefinedConditions": [], "minBookingDays": 90},
        [],
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_approve_application_rejects_invalid_conditions(
    mock_invoice, app, session, client, jwt, conditions_of_approval
):
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        rv = client.post("/applications", json=json.load(f), headers=headers)
        application_number = rv.json["header"]["applicationNumber"]
        application = Application.find_by_application_number(application_number=application_number)
        application.payment_status = PaymentStatus.COMPLETED.value
        application.status = Application.Status.FULL_REVIEW
        application.save()

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code

        rv = client.put(
            f"/applications/{application_number}/status",
            json={
                "status": Application.Status.FULL_REVIEW_APPROVED,
                "conditionsOfApproval": conditions_of_approval,
            },
            headers=staff_headers,
        )
        assert HTTPStatus.BAD_REQUEST == rv.status_code

        application = Application.find_by_application_number(application_number=application_number)
        assert application.status == Application.Status.FULL_REVIEW


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_set_aside_application_refusal_decision(app, session, client, jwt):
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
        status_update_request = {"status": "DECLINED"}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED
        assert response_json.get("header").get("hostStatus") == "Declined"
        assert response_json.get("header").get("examinerStatus") == "Declined"
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("examinerActions") == ["SET_ASIDE"]
        assert response_json.get("header").get("hostActions") == []
        assert response_json.get("header").get("isSetAside") is False

        set_aside_request = {"content": "Test Set Aside Content"}
        rv = client.post(
            f"/applications/{application_number}/decision/set-aside", json=set_aside_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED
        assert response_json.get("header").get("isSetAside") is True
        assert response_json.get("header").get("examinerActions") == ["APPROVE", "REJECT"]


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_refuse_application_after_set_aside(app, session, client, jwt):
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
        status_update_request = {"status": "DECLINED"}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED
        assert response_json.get("header").get("hostStatus") == "Declined"
        assert response_json.get("header").get("examinerStatus") == "Declined"
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("examinerActions") == ["SET_ASIDE"]
        assert response_json.get("header").get("hostActions") == []
        assert response_json.get("header").get("isSetAside") is False

        set_aside_request = {"content": "Test Set Aside Content"}
        rv = client.post(
            f"/applications/{application_number}/decision/set-aside", json=set_aside_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED
        assert response_json.get("header").get("isSetAside") is True
        assert response_json.get("header").get("examinerActions") == ["APPROVE", "REJECT"]

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        rv = client.put(f"/applications/{application_number}/assign", headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        status_update_request = {"status": "DECLINED"}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED
        assert response_json.get("header").get("hostStatus") == "Declined"
        assert response_json.get("header").get("examinerStatus") == "Declined"
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("examinerActions") == ["SET_ASIDE"]
        assert response_json.get("header").get("hostActions") == []
        assert response_json.get("header").get("isSetAside") is False


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_examiner_approve_application_after_set_aside(app, session, client, jwt):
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
        status_update_request = {"status": "DECLINED"}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED
        assert response_json.get("header").get("hostStatus") == "Declined"
        assert response_json.get("header").get("examinerStatus") == "Declined"
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("examinerActions") == ["SET_ASIDE"]
        assert response_json.get("header").get("hostActions") == []
        assert response_json.get("header").get("isSetAside") is False

        set_aside_request = {"content": "Test Set Aside Content"}
        rv = client.post(
            f"/applications/{application_number}/decision/set-aside", json=set_aside_request, headers=staff_headers
        )
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.DECLINED
        assert response_json.get("header").get("isSetAside") is True
        assert response_json.get("header").get("examinerActions") == ["APPROVE", "REJECT"]

        staff_headers = create_header(jwt, [STRR_EXAMINER], "Account-Id")
        status_update_request = {"status": "FULL_REVIEW_APPROVED"}
        rv = client.put(f"/applications/{application_number}/status", json=status_update_request, headers=staff_headers)
        assert HTTPStatus.OK == rv.status_code
        response_json = rv.json
        assert response_json.get("header").get("status") == Application.Status.FULL_REVIEW_APPROVED
        assert response_json.get("header").get("hostStatus") == "Approved"
        assert response_json.get("header").get("examinerStatus") == "Approved – Examined"
        assert response_json.get("header").get("assignee").get("username") is not None
        assert response_json.get("header").get("examinerActions") == []
        assert response_json.get("header").get("hostActions") == []
        assert response_json.get("header").get("isSetAside") is False
        assert response_json.get("header").get("registrationId") is not None
        assert response_json.get("header").get("registrationNumber") is not None


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_user_search_applications(session, client, jwt):
    """Test user search applications endpoint filtered by account."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code

        rv = client.get("/applications/user/search", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        response_json = rv.json
        assert "applications" in response_json
        assert "total" in response_json
        assert "page" in response_json
        assert "limit" in response_json
        assert len(response_json.get("applications")) >= 1


def test_user_search_applications_missing_account_id(session, client, jwt):
    """Test user search applications returns error without Account-Id header."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    rv = client.get("/applications/user/search", headers=headers)
    assert rv.status_code == HTTPStatus.BAD_REQUEST


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_user_search_applications_filters_by_account(session, client, jwt):
    """Test user search applications only returns applications for the user's account."""
    with open(CREATE_HOST_REGISTRATION_REQUEST) as f:
        headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
        headers["Account-Id"] = ACCOUNT_ID
        json_data = json.load(f)
        rv = client.post("/applications", json=json_data, headers=headers)
        assert HTTPStatus.OK == rv.status_code

        headers["Account-Id"] = ACCOUNT_ID
        rv = client.get("/applications/user/search", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        response_json = rv.json
        assert len(response_json.get("applications")) >= 1

        headers["Account-Id"] = 9999
        rv = client.get("/applications/user/search", headers=headers)
        assert rv.status_code == HTTPStatus.OK
        response_json = rv.json
        assert len(response_json.get("applications")) == 0


def test_user_search_applications_short_search_text(session, client, jwt):
    """Test user search applications returns error for short search text."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    rv = client.get("/applications/user/search?text=ab", headers=headers)
    assert rv.status_code == HTTPStatus.BAD_REQUEST
