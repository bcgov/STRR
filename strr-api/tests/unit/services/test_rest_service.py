# Copyright © 2026 Province of British Columbia
"""Tests for the shared REST client."""

import logging

import pytest

from strr_api.services.rest_service import RestService


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_request_sends_token_without_logging_it(method, app_ctx, caplog, mocker):
    token = "synthetic-request-token"
    request = mocker.patch(f"strr_api.services.rest_service.requests.{method}")

    with caplog.at_level(logging.DEBUG):
        getattr(RestService, method)("https://example.test", token=token)

    assert request.call_args.kwargs["headers"]["Authorization"] == f"Bearer {token}"
    assert token not in caplog.text
