"""Offline coverage for the shared STRR feature flags."""

import logging
import os

import pytest
from flask import Flask
from ldclient.integrations.test_data import TestData as FlagData
from ldclient.interfaces import DataSourceState, DataSourceStatus, FlagChange

from strr_api.models import User
from strr_api.services.flags import PLATFORM_API_GRACE_PERIOD, RENEWAL_GRACE_PERIOD, flags


@pytest.fixture
def service(monkeypatch):
    """Use a fresh Flask app without a database or a real SDK key."""
    monkeypatch.setenv("K_REVISION", "test-revision")
    app = Flask(__name__)
    with app.app_context():
        yield app
        flags.close(app)


def test_shared_defaults_are_off(service, ld, caplog):
    caplog.set_level(logging.DEBUG)
    flags.init_app(service, (RENEWAL_GRACE_PERIOD, PLATFORM_API_GRACE_PERIOD), td=ld)
    for key in (RENEWAL_GRACE_PERIOD, PLATFORM_API_GRACE_PERIOD):
        assert flags.value(key) is False
        assert not flags.is_on(key)
        assert f"startup {key}=False" in caplog.text
    assert flags.value("unknown") is None
    assert any(record.levelno == logging.DEBUG for record in caplog.records)


def test_job_logs_execution_when_revision_is_missing(service, ld, monkeypatch, caplog):
    monkeypatch.delenv("K_REVISION")
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "test-job-run")
    caplog.set_level(logging.INFO)
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,), td=ld)
    assert "revision=test-job-run" in caplog.text


def test_changes_and_non_boolean_values(service):
    data = FlagData.data_source()
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,), td=data)
    for enabled in (True, False):
        data.update(data.flag(RENEWAL_GRACE_PERIOD).variation_for_all(enabled))
        assert flags.is_on(RENEWAL_GRACE_PERIOD) is enabled
    data.update(data.flag("label").value_for_all("false"))
    assert flags.value("label") == "false"
    assert not flags.is_on("label")


@pytest.mark.parametrize(
    "user_key,account_id,expected",
    [
        (None, None, False),
        ("target-user", None, True),
        (None, "target-account", True),
        ("target-user", "other-account", True),
        ("other-user", "target-account", True),
        ("other-user", "other-account", False),
    ],
)
def test_targeting(service, user_key, account_id, expected):
    data = FlagData.data_source()
    data.update(
        data.flag(PLATFORM_API_GRACE_PERIOD)
        .fallthrough_variation(False)
        .variation_for_user("target-user", True)
        .variation_for_key("account", "target-account", True)
    )
    flags.init_app(service, (PLATFORM_API_GRACE_PERIOD,), td=data)
    user = User(sub=user_key) if user_key else None
    assert flags.is_on(PLATFORM_API_GRACE_PERIOD, user, account_id) is expected


def test_no_key_never_opens_a_connection(service, mocker, caplog):
    get_client = mocker.patch("strr_api.services.flags.ldclient.get")
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,))
    get_client.assert_not_called()
    assert service.extensions["featureflags"] is None
    assert not flags.is_on(RENEWAL_GRACE_PERIOD)
    assert "no SDK key" in caplog.text


@pytest.fixture
def sdk(service, mocker):
    """Capture listener registration without opening a network connection."""
    service.config["LD_SDK_KEY"] = "mock-key"
    mocker.patch("strr_api.services.flags.ldclient.set_config")
    client = mocker.patch("strr_api.services.flags.ldclient.get").return_value
    client.is_initialized.return_value = True
    client.data_source_status_provider.status.state = DataSourceState.VALID
    client.variation.return_value = True
    return client


def test_startup_timeout_then_recovery(service, sdk, caplog):
    sdk.is_initialized.return_value = False
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,))
    assert not flags.is_on(RENEWAL_GRACE_PERIOD)
    sdk.variation.assert_not_called()
    assert "startup wait" in caplog.text
    sdk.is_initialized.return_value = True
    assert flags.is_on(RENEWAL_GRACE_PERIOD)


def test_interruption_ignores_cached_on_value_and_logs_recovery(service, sdk, caplog):
    caplog.set_level(logging.INFO)
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,))
    listener = sdk.data_source_status_provider.add_listener.call_args.args[0]
    assert flags.is_on(RENEWAL_GRACE_PERIOD)
    caplog.clear()
    listener(DataSourceStatus(DataSourceState.INITIALIZING, 0, None))
    assert not caplog.records
    for state in (DataSourceState.INTERRUPTED, DataSourceState.OFF, DataSourceState.VALID):
        status = DataSourceStatus(state, 0, None)
        sdk.data_source_status_provider.status = status
        listener(status)
        assert flags.is_on(RENEWAL_GRACE_PERIOD) is (state == DataSourceState.VALID)
    assert any(r.levelno == logging.WARNING and "interrupted" in r.message for r in caplog.records)
    assert any(r.levelno == logging.INFO and "recovered" in r.message for r in caplog.records)


def test_listener_uses_its_own_client_and_only_the_service_flags(service, sdk, caplog):
    caplog.set_level(logging.INFO)
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,))
    listener = sdk.flag_tracker.add_listener.call_args.args[0]
    sdk.variation.return_value = False
    with Flask("other").app_context():
        listener(FlagChange(PLATFORM_API_GRACE_PERIOD))
        listener(FlagChange(RENEWAL_GRACE_PERIOD))
    assert PLATFORM_API_GRACE_PERIOD not in caplog.text
    assert f"startup {RENEWAL_GRACE_PERIOD}=True" in caplog.text
    assert f"changed {RENEWAL_GRACE_PERIOD}=False" in caplog.text
    for record in caplog.records:
        if record.name == "strr_api.services.flags":
            assert f"pid={os.getpid()} revision=test-revision" in record.message
    assert "mock-key" not in caplog.text


def test_evaluation_error_falls_back_without_logging_identity(service, sdk, caplog):
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,))
    sdk.variation.side_effect = RuntimeError("mock-key")
    assert not flags.is_on(RENEWAL_GRACE_PERIOD, User(sub="private-user"), "private-account")
    assert any(r.levelno == logging.WARNING and "checking" in r.message for r in caplog.records)
    assert all(value not in caplog.text for value in ("mock-key", "private-user", "private-account"))


def test_client_failure_does_not_prevent_startup(service, mocker, caplog):
    service.config["LD_SDK_KEY"] = "mock-key"
    mocker.patch("strr_api.services.flags.ldclient.set_config", side_effect=RuntimeError("mock-key"))
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,))
    assert not flags.is_on(RENEWAL_GRACE_PERIOD)
    assert "mock-key" not in caplog.text
    assert "could not start" in caplog.text


def test_close_does_not_reopen_or_use_cached_flags(service, sdk):
    flags.init_app(service, (RENEWAL_GRACE_PERIOD,))
    listener = sdk.data_source_status_provider.add_listener.call_args.args[0]
    flags.close(service)
    flags.close(service)
    sdk.data_source_status_provider.remove_listener.assert_called_once_with(listener)
    sdk.close.assert_called_once_with()
    assert not flags.is_on(RENEWAL_GRACE_PERIOD)
