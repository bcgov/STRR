"""LaunchDarkly feature flags shared by the STRR API and jobs."""

import logging
import os
from typing import Any

import ldclient
from flask import Flask, current_app
from ldclient import Config, Context, LDClient
from ldclient.integrations.test_data import TestData
from ldclient.interfaces import DataSourceState, DataSourceStatus, FlagChange

from strr_api.models import User

RENEWAL_GRACE_PERIOD = "enable-renewal-grace-period"
PLATFORM_API_GRACE_PERIOD = "enable-platform-api-grace-period"


def _log(level, message, *args):
    revision = os.getenv("K_REVISION") or os.getenv("CLOUD_RUN_EXECUTION") or "local"
    logging.getLogger(__name__).log(level, "LaunchDarkly pid=%s revision=%s " + message, os.getpid(), revision, *args)


def _context(user: User | None, account_id: str | None) -> Context:
    if user and account_id:
        return Context.create_multi(Context.create(user.sub), Context.create(account_id, "account"))
    if user:
        return Context.create(user.sub)
    if account_id:
        return Context.create(account_id, "account")
    return Context.builder("anonymous").anonymous(True).build()


def _evaluate(client: LDClient | None, flag: str, user=None, account_id=None) -> Any:
    _log(logging.DEBUG, "checking %s", flag)
    try:
        if not client or not client.is_initialized():
            return None
        # An initialized SDK can still serve cached values while disconnected.
        if client.data_source_status_provider.status.state in (DataSourceState.INTERRUPTED, DataSourceState.OFF):
            return None
        return client.variation(flag, _context(user, account_id), None)
    except Exception:
        _log(logging.WARNING, "failed checking %s, defaulting to off", flag)
        return None


def _stream_status(status: DataSourceStatus):
    if status.state in (DataSourceState.INTERRUPTED, DataSourceState.OFF):
        _log(logging.WARNING, "streaming interrupted (%s)", status.state.name)
    elif status.state == DataSourceState.VALID:
        _log(logging.INFO, "streaming recovered")


def _observe(client: LDClient | None, keys: tuple[str, ...]):
    """SDK listeners run outside Flask, so use the client for this process directly."""

    def changed(change: FlagChange):
        if change.key in keys:
            _log(logging.INFO, "changed %s=%s", change.key, _evaluate(client, change.key) is True)

    if client:
        client.flag_tracker.add_listener(changed)
        client.data_source_status_provider.add_listener(_stream_status)
        if client.is_initialized():
            _log(logging.INFO, "connected")
        else:
            _log(logging.WARNING, "not connected after startup wait, defaulting to off")
    for key in keys:
        _log(logging.INFO, "startup %s=%s", key, _evaluate(client, key) is True)


class Flags:
    """Evaluate STRR feature flags for the current Flask application."""

    @staticmethod
    def init_app(app: Flask, keys: tuple[str, ...], *, td: TestData | None = None):
        """Start the SDK once per service, or use an isolated test data source."""
        client = None
        try:
            if td is not None:
                client = LDClient(
                    Config("testing", update_processor_class=td, send_events=False, diagnostic_opt_out=True)
                )
            elif sdk_key := app.config.get("LD_SDK_KEY"):
                ldclient.set_config(Config(sdk_key))
                client = ldclient.get()
            else:
                _log(logging.WARNING, "no SDK key, defaulting to off")
        except Exception:
            _log(logging.WARNING, "could not start client, defaulting to off")
        app.extensions["featureflags"] = client
        _observe(client, keys)

    @staticmethod
    def value(flag: str, user: User | None = None, account_id: str | None = None) -> Any:
        """Return the variation or None if it cannot be evaluated."""
        client = current_app.extensions.get("featureflags") if current_app else None
        return _evaluate(client, flag, user, account_id)

    def is_on(self, flag: str, user: User | None = None, account_id: str | None = None) -> bool:
        """Only a boolean true enables a feature."""
        return self.value(flag, user, account_id) is True

    @staticmethod
    def close(app: Flask):
        """Flush evaluation events when a job or worker exits."""
        client = app.extensions.pop("featureflags", None)
        if client:
            # The SDK also reports OFF during an intentional shutdown.
            client.data_source_status_provider.remove_listener(_stream_status)
            client.close()


flags = Flags()
