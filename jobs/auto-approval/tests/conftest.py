"""Pytest configuration and shared fixtures for auto-approval."""

import pytest

pytest_plugins = [
    "strr_test_utils.utils_fixtures",
    "strr_test_utils.db_fixtures",
    "strr_test_utils.redis_fixtures",
    "strr_test_utils.approval_fixtures",
]


@pytest.fixture(scope="session")
def db_driver():
    """Connect with pg8000, as the deployed job does, so approvals bind values the same way."""
    return "pg8000"
