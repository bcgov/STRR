"""Shared helpers for API integration tests."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from werkzeug.test import TestResponse

from strr_api.validators.DocumentUploadValidator import MAX_FILE_SIZE, MAX_REQUEST_OVERHEAD

# Minimal valid PDF, for upload tests (the API checks uploaded files' leading bytes).
PDF_BYTES = (Path(__file__).resolve().parent.parent / "mocks" / "file" / "document_upload.pdf").read_bytes()
# JPEG signature (SOI + APP0/JFIF marker) plus padding: enough for the API's leading-bytes check.
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 32


def oversized_upload_bytes() -> bytes:
    """A PDF too large for limit_document_upload_size's request cap, so the body alone exceeds it."""
    return PDF_BYTES + b"\x00" * (MAX_FILE_SIZE + MAX_REQUEST_OVERHEAD + 1 - len(PDF_BYTES))


def assert_rejected_by_upload_size_cap(rv: TestResponse) -> None:
    """Assert a 413 from limit_document_upload_size, not from validate_document_upload's file-size check."""
    assert_status(rv, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    # Werkzeug's RequestEntityTooLarge description. The app registers no HTTPException handler, so this
    # arrives as Flask's default HTML error page rather than JSON; match the text, not a JSON field.
    assert "exceeds the capacity limit" in rv.get_data(as_text=True)


PUBLIC_ROUTES = frozenset(
    {
        ("GET", "/ops/healthz"),
        ("GET", "/ops/readyz"),
        ("GET", "/meta/info"),
    }
)


def tests_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def load_mock_json(*parts: str) -> Any:
    """Load JSON from ``tests/mocks/json`` (paths relative to that dir)."""
    path = tests_dir() / "mocks" / "json" / Path(*parts)
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def resolve_path(rule: str) -> str:
    """Turn a Werkzeug ``rule`` into a concrete URL for smoke / auth tests."""
    if "/<path:action>" in rule:
        if "permits" in rule:
            return rule.replace("<path:action>", ":validatePermit")
        return rule.replace("<path:action>", "requirements")
    path = rule
    # Distinct paths so parametrized test ids stay unique for string vs default converter.
    path = path.replace("<string:application_number>", "9000002")
    path = path.replace("<application_number>", "9000001")
    path = path.replace("<int:registration_id>", "1")
    path = path.replace("<registration_number>", "R9000001")
    path = path.replace("<int:snapshot_id>", "1")
    path = path.replace("<file_key>", "fake-file-key")
    return path


def resolve_path_for_unauth(rule: str) -> str:
    """Like ``resolve_path`` but adds minimal query strings where routes expect them."""
    p = resolve_path(rule)
    if p == "/accounts/search":
        return f"{p}?name=test"
    if p == "/applications/search":
        return f"{p}?text=test"
    if p == "/registrations/search":
        return f"{p}?text=test"
    if p.endswith("/user/search"):
        return f"{p}?text=test"
    return p


def assert_status(rv: TestResponse, expected: HTTPStatus | int, msg: str = "") -> None:
    assert rv.status_code == int(expected), msg or f"expected {expected}, got {rv.status_code}: {rv.data!r}"


def assert_json_keys(rv: TestResponse, *keys: str) -> dict[str, Any]:
    assert rv.is_json, "response is not JSON"
    data = rv.get_json()
    assert isinstance(data, dict), data
    for k in keys:
        assert k in data, f"missing key {k!r} in {data!r}"
    return data


def routes_with_prefix(routes: frozenset[tuple[str, str]], prefix: str) -> list[tuple[str, str]]:
    """Return sorted (method, rule) pairs under ``prefix`` (exact rule or ``prefix/…``)."""
    out = [(m, r) for m, r in routes if r == prefix or r.startswith(prefix + "/")]
    return sorted(out)


def unauthenticated_request(client, method: str, path: str):
    """Perform one HTTP call without ``Authorization`` (for auth contract tests)."""
    if method == "GET":
        return client.get(path)
    if method == "DELETE":
        return client.delete(path)
    if method == "POST" and path == "/documents":
        return client.post(path, data={}, content_type="multipart/form-data")
    if method in ("POST", "PUT", "PATCH", "QUERY"):
        return client.open(path, method=method, json={})
    raise ValueError(method)


def collect_strr_routes(app) -> frozenset[tuple[str, str]]:
    """All (method, rule) for the app excluding Flasgger and static."""
    out: set[tuple[str, str]] = set()
    for rule in app.url_map.iter_rules():
        if rule.endpoint.startswith("flasgger") or rule.endpoint == "static":
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            out.add((method, rule.rule))
    return frozenset(out)


def protected_routes_with_prefix(app, prefix: str) -> list[tuple[str, str]]:
    """Collect protected routes matching ``prefix`` from the running app map."""
    return routes_with_prefix(collect_strr_routes(app) - PUBLIC_ROUTES, prefix)


def assert_unauthenticated_returns_401_for_protected_prefix(client, app, prefix: str) -> None:
    """Assert every protected route under ``prefix`` returns 401 without ``Authorization``."""
    rows = protected_routes_with_prefix(app, prefix)
    assert rows, f"expected at least one protected {prefix} route"
    for method, rule in rows:
        path = resolve_path_for_unauth(rule)
        rv = unauthenticated_request(client, method, path)
        assert rv.status_code == HTTPStatus.UNAUTHORIZED, f"{method} {rule}"


def assert_noc_ends_on_eighth_day(noc: dict) -> None:
    """Assert that the NOC ends at 11:59:59 pm Vancouver time on the eighth day after the day it was sent."""
    vancouver = ZoneInfo("America/Vancouver")
    sent = datetime.fromisoformat(noc["nocSentDate"]).astimezone(vancouver)
    end = datetime.fromisoformat(noc["nocEndDate"]).astimezone(vancouver)
    assert end.date() == sent.date() + timedelta(days=8)
    assert end.time() == time(23, 59, 59)
