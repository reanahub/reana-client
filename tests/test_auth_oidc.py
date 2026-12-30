# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.
"""REANA client OIDC authentication tests."""

import json
import logging
import os
import subprocess
import sys
import time
import warnings
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
import urllib3
from mock import Mock

from reana_client import config
from reana_client.auth import oidc
from reana_client.auth import storage
from reana_client.auth.storage import (
    get_active_server,
    get_server_entry,
    load_config,
    normalize_server_url,
    upsert_server_entry,
)
from reana_client.version import __version__


class MockResponse:
    """Small requests response double."""

    _REDIRECT_STATI = (301, 302, 303, 307, 308)

    def __init__(self, payload, ok=True, status_code=200, headers=None):
        """Initialize response double."""
        self._payload = payload
        self.ok = ok
        self.status_code = status_code
        self.text = str(payload)
        self.headers = headers or {}

    def json(self):
        """Return response payload."""
        return self._payload

    @property
    def is_redirect(self):
        """Mirror ``requests.Response.is_redirect``."""
        return "location" in self.headers and self.status_code in self._REDIRECT_STATI

    @property
    def is_permanent_redirect(self):
        """Mirror ``requests.Response.is_permanent_redirect``."""
        return "location" in self.headers and self.status_code in (301, 308)


def test_credentials_are_stored_with_restrictive_permissions(tmp_path, monkeypatch):
    """Test credential store path, server normalization, and file permissions."""
    config_path = tmp_path / "reana-client.json"
    tmp_path.chmod(0o755)
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))

    upsert_server_entry(
        "HTTPS://reana.example.org/",
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "access_token": "access",
        },
    )

    assert normalize_server_url("HTTPS://reana.example.org/") == (
        "https://reana.example.org"
    )
    assert normalize_server_url("localhost:5000/") == "https://localhost:5000"
    # DNS hostnames are case-insensitive; two URLs differing only in host
    # casing must normalize to the same credential-store key.
    assert normalize_server_url("https://REANA.example.org/") == (
        "https://reana.example.org"
    )
    assert normalize_server_url("http://LOCALHOST:5000/") == ("http://localhost:5000")
    assert normalize_server_url("https://reana.example.org:30443//?#") == (
        "https://reana.example.org:30443"
    )
    assert normalize_server_url("https://reana.example.org:65535") == (
        "https://reana.example.org:65535"
    )
    with pytest.raises(ValueError, match="must use HTTPS"):
        normalize_server_url("ftp://localhost/")
    assert load_config()["active_server"] == "https://reana.example.org"
    assert get_server_entry("https://reana.example.org")["access_token"] == "access"
    assert oct(config_path.stat().st_mode & 0o777) == "0o600"
    assert oct(config_path.parent.stat().st_mode & 0o777) == "0o755"


@pytest.mark.parametrize(
    ("server_url", "normalized"),
    [
        ("http://localhost:5000/", "http://localhost:5000"),
        ("http://127.0.0.1:5000/", "http://127.0.0.1:5000"),
        ("http://127.42.0.1:5000/", "http://127.42.0.1:5000"),
        ("http://[::1]:5000/", "http://[::1]:5000"),
    ],
)
def test_loopback_http_server_urls_match_go_client_policy(server_url, normalized):
    """Test shared credentials accept every loopback form allowed by Go."""
    assert normalize_server_url(server_url) == normalized


@pytest.mark.parametrize(
    "server_url",
    [
        "http://localhost.example.org:5000",
        "http://192.168.1.2:5000",
        "http://reana.example.org",
    ],
)
def test_non_loopback_http_server_urls_remain_rejected(server_url):
    """Test HTTP remains unavailable beyond explicitly local servers."""
    with pytest.raises(ValueError, match="must use HTTPS"):
        normalize_server_url(server_url)


@pytest.mark.parametrize(
    "server_url",
    [
        "https://:443",
        "https://someuser:somepassword@",
        "https://reana.example.org:",
        "https://reana.example.org:0",
        "https://reana.example.org:65536",
        "https://reana.example.org:abc",
        "https://reana example.org",
        "https://[fe80::1%25eth0]",
        "http://[::1%25lo]:5000",
    ],
)
def test_malformed_server_urls_are_refused(server_url):
    """Test a URL without a usable host or port is refused."""
    with pytest.raises(ValueError):
        normalize_server_url(server_url)


@pytest.mark.parametrize(
    "server_url",
    [
        "https://reana.example.org/workflows/123",
        "https://reana.example.org/%2F",
        "https://reana.example.org/;param",
        "https://reana.example.org/?search=x",
        "https://reana.example.org/#top",
        "https://someuser:somepassword@reana.example.org",
        "https://someuser@reana.example.org",
    ],
)
def test_server_urls_must_be_top_level(server_url):
    """Test a URL inside a server is refused without showing credentials."""
    with pytest.raises(ValueError) as error:
        normalize_server_url(server_url)
    message = str(error.value)
    assert message.endswith("such as https://reana.example.org")
    assert "someuser" not in message and "somepassword" not in message


def test_go_loopback_credentials_can_be_loaded(tmp_path, monkeypatch):
    """Test Python reads a loopback credential entry written by Go."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "http://127.0.0.1:5000"
    storage.save_config(
        {
            "active_server": server_url,
            "servers": {server_url: {"access_token": "go-client-token"}},
        }
    )

    assert get_active_server() == server_url
    assert get_server_entry(server_url)["access_token"] == "go-client-token"


def test_default_config_directory_has_restrictive_permissions(tmp_path, monkeypatch):
    """Test the dedicated default config directory is restricted."""
    config_path = tmp_path / ".config" / "reana" / "reana-client.json"
    monkeypatch.delenv("REANA_CLIENT_CONFIG", raising=False)
    monkeypatch.setattr(storage, "DEFAULT_CONFIG_PATH", str(config_path))

    storage.save_config(storage.empty_config())

    assert oct(config_path.parent.stat().st_mode & 0o777) == "0o700"


def test_get_access_token_refreshes_expiring_token(tmp_path, monkeypatch):
    """Test refresh-token grant updates stored credentials."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    upsert_server_entry(
        "https://reana.example.org",
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "device_authorization_endpoint": "https://issuer.example.org/device",
            "access_token": "old-access",
            "access_token_expires_at": oidc.format_timestamp(
                oidc.utcnow() + timedelta(seconds=10)
            ),
            "refresh_token": "old-refresh",
        },
    )

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        assert url == "https://issuer.example.org/token"
        assert data["grant_type"] == "refresh_token"
        assert data["refresh_token"] == "old-refresh"
        assert verify is True
        return MockResponse(
            {
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "expires_in": 3600,
            }
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    assert oidc.get_access_token() == "new-access"
    server_entry = get_server_entry("https://reana.example.org")
    assert server_entry["access_token"] == "new-access"
    assert server_entry["refresh_token"] == "new-refresh"


def test_parse_timestamp_returns_none_for_absent_value():
    """No stored expiry is not the same as an unusable one."""
    assert oidc.parse_timestamp(None) is None
    assert oidc.parse_timestamp("") is None


def test_parse_timestamp_accepts_timezone_aware_value():
    assert oidc.parse_timestamp("2024-01-01T00:00:00Z") == datetime(
        2024, 1, 1, tzinfo=timezone.utc
    )


@pytest.mark.parametrize(
    "value",
    ["not-a-timestamp", "2024-13-40T00:00:00Z", 4070908800, 0, False],
    ids=["not-iso8601", "invalid-calendar-date", "number", "zero", "false"],
)
def test_parse_timestamp_rejects_malformed_value(value):
    with pytest.raises(ValueError):
        oidc.parse_timestamp(value)


def test_parse_timestamp_rejects_timezone_naive_value():
    """A naive datetime can't be safely compared against aware ``utcnow()``."""
    with pytest.raises(ValueError, match="UTC offset"):
        oidc.parse_timestamp("2024-01-01T00:00:00")


def test_access_token_valid_true_for_future_expiry():
    entry = {
        "access_token": "token",
        "access_token_expires_at": oidc.format_timestamp(
            oidc.utcnow() + timedelta(hours=1)
        ),
    }
    assert oidc._access_token_valid(entry) is True


def test_access_token_valid_false_for_expired_expiry():
    entry = {
        "access_token": "token",
        "access_token_expires_at": oidc.format_timestamp(
            oidc.utcnow() - timedelta(hours=1)
        ),
    }
    assert oidc._access_token_valid(entry) is False


def test_access_token_valid_false_for_earliest_expiry():
    """Applying the leeway must not go below the minimum ``datetime``."""
    entry = {
        "access_token": "token",
        "access_token_expires_at": "0001-01-01T00:00:00Z",
    }
    assert oidc._access_token_valid(entry) is False


@pytest.mark.parametrize(("expires_in", "valid"), [(50, False), (70, True)])
def test_access_token_valid_applies_expiry_leeway(expires_in, valid):
    """A token that is about to expire is refreshed before it is used."""
    entry = {
        "access_token": "token",
        "access_token_expires_at": oidc.format_timestamp(
            oidc.utcnow() + timedelta(seconds=expires_in)
        ),
    }
    assert oidc._access_token_valid(entry) is valid


@pytest.mark.parametrize(
    "expires_at",
    ["not-a-timestamp", "2024-01-01T00:00:00", 4070908800, 0, False],
    ids=["malformed", "timezone-naive", "number", "zero", "false"],
)
def test_access_token_valid_fails_closed_on_unusable_expiry(expires_at):
    """An unusable stored expiry must not be trusted forever.

    Mirrors reana-client-go's ``accessTokenValid``, which also fails closed
    (triggers a refresh) rather than treating an unparseable expiry as valid.
    """
    entry = {"access_token": "token", "access_token_expires_at": expires_at}
    assert oidc._access_token_valid(entry) is False


@pytest.mark.parametrize(
    "expires_at",
    ["not-a-timestamp", "2024-01-01T00:00:00", 4070908800, 0, False],
    ids=["malformed", "timezone-naive", "number", "zero", "false"],
)
def test_get_access_token_refreshes_when_stored_expiry_is_unusable(
    tmp_path, monkeypatch, expires_at
):
    """An unusable stored expiry follows the normal refresh path, not a crash."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    upsert_server_entry(
        "https://reana.example.org",
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "old-access",
            "access_token_expires_at": expires_at,
            "refresh_token": "old-refresh",
        },
    )

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        assert data["grant_type"] == "refresh_token"
        assert data["refresh_token"] == "old-refresh"
        return MockResponse(
            {
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "expires_in": 3600,
            }
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    assert oidc.get_access_token() == "new-access"


def test_get_access_token_reports_login_instruction_when_expiry_unusable_and_no_refresh_token(
    tmp_path, monkeypatch
):
    """No refresh credentials plus an unusable expiry must fail closed, not crash."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    upsert_server_entry(
        "https://reana.example.org",
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "old-access",
            "access_token_expires_at": "2024-01-01T00:00:00",
        },
    )

    with pytest.raises(oidc.AuthenticationError, match="reana-client login"):
        oidc.get_access_token()


def test_refresh_credentials_releases_lock_before_network_call(tmp_path, monkeypatch):
    """The credential-store lock must not be held across the token request.

    A slow or unresponsive issuer would otherwise block every other
    concurrent ``reana-client`` invocation on the machine for the full
    request timeout, since ``get_access_token()`` takes the same lock
    before delegating here. Verified directly against the real OS-level
    lock file (not a mock), from inside the mocked network call itself.
    """
    import fcntl

    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    upsert_server_entry(
        "https://reana.example.org",
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "old-access",
            "access_token_expires_at": oidc.format_timestamp(
                oidc.utcnow() + timedelta(seconds=10)
            ),
            "refresh_token": "old-refresh",
        },
    )

    lock_path = str(config_path) + ".lock"

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        # A second, independent file handle on the same lock file must be
        # able to acquire it *right now*, non-blocking, proving
        # get_access_token()/refresh_credentials() released it before
        # making this request rather than holding it for the duration.
        probe = open(lock_path, "a+", encoding="utf-8")
        try:
            fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
        except BlockingIOError:
            pytest.fail("credential store lock is still held during the network call")
        finally:
            probe.close()
        return MockResponse(
            {"access_token": "new-access", "refresh_token": "new-refresh"}
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    assert oidc.get_access_token() == "new-access"


def test_logout_holds_lock_across_revocation_request(tmp_path, monkeypatch):
    """logout() must hold the credential-store lock for its whole duration.

    Unlike refresh (a hot path, fixed to release the lock around its
    network call), logout is a rare, one-shot action -- holding the lock
    across its revocation request has no throughput cost and prevents a
    concurrent refresh from rotating the token between logout's read and
    its final clear, which would otherwise revoke a stale token while
    wiping a live, newly-rotated one from local disk without ever
    revoking it at the issuer. Verified directly against the real
    OS-level lock file (not a mock), from inside the mocked network call.
    """
    import fcntl

    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    upsert_server_entry(
        server_url,
        {
            "client_id": "reana-cli",
            "revocation_endpoint": "https://issuer.example.org/revoke",
            "access_token": "old-access",
            "refresh_token": "old-refresh",
        },
    )

    lock_path = str(config_path) + ".lock"

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        probe = open(lock_path, "a+", encoding="utf-8")
        try:
            fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
            pytest.fail(
                "credential store lock was NOT held during logout's "
                "revocation request"
            )
        except BlockingIOError:
            pass  # expected: the lock is held, as it should be.
        finally:
            probe.close()
        return MockResponse({}, ok=True)

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    warning = oidc.logout(server_url)

    assert warning is None
    server_entry = get_server_entry(server_url)
    assert "access_token" not in server_entry
    assert "refresh_token" not in server_entry


@pytest.mark.parametrize("status_code", [429, 500, 503])
def test_refresh_transient_http_error_preserves_credentials(
    status_code, tmp_path, monkeypatch
):
    """Test retryable refresh failures do not erase stored credentials."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    entry = {
        "issuer": "https://issuer.example.org",
        "client_id": "reana-cli",
        "token_endpoint": "https://issuer.example.org/token",
        "access_token": "old-access",
        "refresh_token": "old-refresh",
    }
    upsert_server_entry(server_url, entry)
    monkeypatch.setattr(
        oidc.requests,
        "post",
        lambda *args, **kwargs: MockResponse(
            {"error": "temporarily_unavailable"},
            ok=False,
            status_code=status_code,
        ),
    )

    with pytest.raises(oidc.AuthenticationError, match="Could not refresh"):
        oidc.refresh_credentials(server_url)

    assert get_server_entry(server_url)["refresh_token"] == "old-refresh"


def test_refresh_network_error_preserves_credentials(tmp_path, monkeypatch):
    """Test a network error leaves credentials available for a retry."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    upsert_server_entry(
        server_url,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "old-access",
            "refresh_token": "old-refresh",
        },
    )

    def raise_connection_error(*args, **kwargs):
        raise oidc.requests.ConnectionError("issuer unavailable")

    monkeypatch.setattr(oidc.requests, "post", raise_connection_error)

    with pytest.raises(
        oidc.AuthenticationError,
        match="Could not connect to .*network request failed",
    ):
        oidc.refresh_credentials(server_url)

    assert get_server_entry(server_url)["refresh_token"] == "old-refresh"


def test_refresh_rejects_stored_cleartext_token_endpoint(tmp_path, monkeypatch):
    """Credentials saved by an older client cannot trigger a cleartext refresh."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    upsert_server_entry(
        server_url,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "http://issuer.example.org/token",
            "access_token": "old-access",
            "refresh_token": "old-refresh",
        },
    )
    monkeypatch.setattr(
        oidc.requests,
        "post",
        lambda *args, **kwargs: pytest.fail("cleartext endpoint must not be called"),
    )

    with pytest.raises(oidc.AuthenticationError, match="token_endpoint.*HTTPS"):
        oidc.refresh_credentials(server_url)

    assert get_server_entry(server_url)["refresh_token"] == "old-refresh"


def test_invalid_refresh_grant_clears_credentials(tmp_path, monkeypatch):
    """Test an invalid refresh grant requires a clean login."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    upsert_server_entry(
        server_url,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "old-access",
            "refresh_token": "invalid-refresh",
        },
    )
    monkeypatch.setattr(
        oidc.requests,
        "post",
        lambda *args, **kwargs: MockResponse(
            {"error": "invalid_grant"}, ok=False, status_code=400
        ),
    )

    with pytest.raises(oidc.AuthenticationError, match="reana-client login"):
        oidc.refresh_credentials(server_url)

    server_entry = get_server_entry(server_url)
    assert "access_token" not in server_entry
    assert "refresh_token" not in server_entry


def test_invalid_grant_does_not_clobber_a_concurrently_rotated_token(
    tmp_path, monkeypatch
):
    """A losing process's invalid_grant must not destroy a winner's fresh token.

    refresh_credentials() no longer holds the credential-store lock across
    the token-endpoint request (fixed for the same reason as PR789-32),
    so two processes can now both read the same stale refresh token before
    either rotates it. One succeeds and stores a new token; the other's
    request is rejected as invalid_grant. The loser's cleanup must only
    clear token material if it's still the exact rejected token on disk --
    not unconditionally, or it would wipe out the winner's valid one too.
    """
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    upsert_server_entry(
        server_url,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "old-access",
            "refresh_token": "stale-refresh",
        },
    )

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        # Simulate a winning concurrent process having already rotated the
        # token on disk while this ("losing") request was in flight.
        upsert_server_entry(
            server_url,
            {
                "access_token": "winner-access",
                "refresh_token": "winner-refresh",
            },
        )
        return MockResponse({"error": "invalid_grant"}, ok=False, status_code=400)

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    with pytest.raises(oidc.AuthenticationError, match="changed by another process"):
        oidc.refresh_credentials(server_url)


def test_refresh_discards_result_after_a_concurrent_logout(tmp_path, monkeypatch):
    """An in-flight refresh must not resurrect credentials cleared by logout.

    refresh_credentials() releases the credential-store lock for the
    duration of its network call. If a concurrent logout() clears the store
    while that call is in flight, the refresh must detect this (via the
    credential epoch bumped by both logout and every successful write) and
    discard its result instead of writing fresh tokens back -- otherwise a
    slow refresh could silently undo an explicit logout.
    """
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    upsert_server_entry(
        server_url,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "revocation_endpoint": "https://issuer.example.org/revoke",
            "access_token": "old-access",
            "refresh_token": "stale-refresh",
        },
    )

    revoke_calls = []

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        if url == "https://issuer.example.org/token":
            # Simulate a concurrent logout clearing the store while this
            # refresh's network request is still in flight.
            storage.clear_token_material(server_url)
            return MockResponse(
                {
                    "access_token": "new-access",
                    "refresh_token": "new-refresh",
                    "expires_in": 3600,
                }
            )
        if url == "https://issuer.example.org/revoke":
            revoke_calls.append(data)
            return MockResponse({}, ok=True)
        raise AssertionError(f"unexpected POST to {url}")

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    with pytest.raises(oidc.AuthenticationError, match="login"):
        oidc.refresh_credentials(server_url)

    entry = get_server_entry(server_url)
    assert "access_token" not in entry
    assert "refresh_token" not in entry
    assert revoke_calls and revoke_calls[0]["token"] == "new-refresh"


def test_discarded_refresh_revocation_does_not_block_other_servers(
    tmp_path, monkeypatch
):
    """A slow discarded-token revocation must leave the credential store usable."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "reana-client.json"))
    server_a = "https://a.example.org"
    server_b = "https://b.example.org"
    upsert_server_entry(
        server_a,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "revocation_endpoint": "https://issuer.example.org/revoke",
            "access_token": "old-access",
            "refresh_token": "old-refresh",
        },
    )
    revocation_started = threading.Event()
    finish_revocation = threading.Event()
    revoke_calls = []

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        if url == "https://issuer.example.org/token":
            # Logout wins while refresh is in flight, forcing the returned
            # tokens to be discarded rather than saved.
            storage.clear_token_material(server_a)
            return MockResponse(
                {
                    "access_token": "discarded-access",
                    "refresh_token": "discarded-refresh",
                    "expires_in": 3600,
                }
            )
        if url == "https://issuer.example.org/revoke":
            revoke_calls.append(data)
            revocation_started.set()
            assert finish_revocation.wait(timeout=10)
            return MockResponse({})
        raise AssertionError(f"unexpected POST to {url}")

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    with ThreadPoolExecutor(max_workers=2) as executor:
        refresh = executor.submit(oidc.refresh_credentials, server_a)
        try:
            assert revocation_started.wait(timeout=5)
            update = executor.submit(
                upsert_server_entry,
                server_b,
                {"access_token": "b-access", "refresh_token": "b-refresh"},
            )
            # Exercise the real credential-store lock from another thread
            # while the issuer's revocation response is still blocked.
            assert update.result(timeout=5)["access_token"] == "b-access"
            assert not refresh.done()
        finally:
            finish_revocation.set()
        with pytest.raises(oidc.AuthenticationError, match="login"):
            refresh.result(timeout=5)

    entry = get_server_entry(server_a)
    assert "access_token" not in entry
    assert "refresh_token" not in entry
    assert get_server_entry(server_b)["refresh_token"] == "b-refresh"
    assert load_config()["active_server"] == server_b
    assert revoke_calls == [
        {
            "client_id": "reana-cli",
            "token": "discarded-refresh",
            "token_type_hint": "refresh_token",
        }
    ]


def test_concurrent_refresh_does_not_undo_an_explicit_switch_to_another_server(
    tmp_path, monkeypatch
):
    """PR777-19: a slow background refresh must not undo a concurrent login.

    Scenario: server A is active and its token is being refreshed in the
    background (e.g. from ``get_access_token()``); while that refresh's
    network request is still in flight, the user runs ``login`` to switch
    to server B. Once the refresh completes, its write-back must not flip
    ``active_server`` back to A -- the user's explicit switch to B must win.
    Drives the real ``refresh_credentials()``/``upsert_server_entry()``
    machinery from two real threads, using the same waiter-thread pattern
    as ``test_loopback_callback_ignores_a_bare_request_and_waits_for_the_real_one``.
    """
    import threading

    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_a = "https://a.example.org"
    server_b = "https://b.example.org"

    upsert_server_entry(
        server_a,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "a-old-access",
            "refresh_token": "a-old-refresh",
        },
    )
    assert load_config()["active_server"] == server_a

    login_started = threading.Event()
    login_done = threading.Event()

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        # Simulate a slow issuer: block the refresh's network call until the
        # concurrent "login" below has switched the active server to B.
        login_started.set()
        assert login_done.wait(timeout=5)
        return MockResponse(
            {
                "access_token": "a-new-access",
                "refresh_token": "a-new-refresh",
                "expires_in": 3600,
            }
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    refresh_result = {}

    def do_refresh():
        refresh_result["entry"] = oidc.refresh_credentials(server_a)

    refresher = threading.Thread(target=do_refresh)
    refresher.start()

    assert login_started.wait(timeout=5)
    # The user explicitly switches to server B while A's refresh is in
    # flight -- equivalent to what login_with_loopback()/
    # login_with_device_flow() do via _store_token_response().
    upsert_server_entry(
        server_b,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "b-access",
            "refresh_token": "b-refresh",
        },
    )
    assert load_config()["active_server"] == server_b
    login_done.set()

    refresher.join(timeout=5)
    assert not refresher.is_alive()
    assert refresh_result["entry"]["access_token"] == "a-new-access"

    # The background refresh's write-back must not have clobbered the
    # user's explicit switch to server B.
    assert load_config()["active_server"] == server_b
    assert get_server_entry(server_a)["access_token"] == "a-new-access"


def test_concurrent_refresh_reuses_winners_result_without_a_redundant_request(
    tmp_path, monkeypatch
):
    """A process that loses the refresh-lock race must not also hit the network.

    ``refresh_credentials()`` serialises the token-endpoint request itself via
    a refresh-scoped advisory lock, separate from the general credential-store
    lock, so that two concurrent CLI processes refreshing the same server
    don't both pay a round-trip against the same refresh token. A process
    that can't acquire the lock should wait for the winner and reuse its
    freshly written access token instead of making its own request.
    """
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    upsert_server_entry(
        server_url,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "old-access",
            "refresh_token": "stale-refresh",
        },
    )

    monkeypatch.setattr(oidc, "try_acquire_refresh_lock", lambda server_url: None)

    def fake_wait(server_url, timeout):
        # Simulate the winning process finishing its refresh while we waited.
        upsert_server_entry(
            server_url,
            {
                "access_token": "winner-access",
                "access_token_expires_at": None,
                "refresh_token": "winner-refresh",
            },
        )
        return True

    monkeypatch.setattr(oidc, "wait_for_refresh_lock", fake_wait)

    def fake_post(*args, **kwargs):
        raise AssertionError(
            "refresh_credentials() should not perform its own network "
            "request after reusing a concurrent winner's result"
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    result = oidc.refresh_credentials(server_url)
    assert result["access_token"] == "winner-access"


def test_waiter_recontends_after_failed_refresh_leader(tmp_path, monkeypatch):
    """A failed leader releases one serialized successor, not every waiter."""
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "reana-client.json"))
    server_url = "https://reana.example.org"
    upsert_server_entry(
        server_url,
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "access_token": "expired-access",
            "access_token_expires_at": "1970-01-01T00:00:01+00:00",
            "refresh_token": "surviving-refresh",
        },
    )
    leadership = iter([None, object()])
    monkeypatch.setattr(oidc, "try_acquire_refresh_lock", lambda _url: next(leadership))
    monkeypatch.setattr(oidc, "wait_for_refresh_lock", lambda _url, timeout: True)
    monkeypatch.setattr(oidc, "release_refresh_lock", lambda _lock: None)
    posts = []

    def fake_post(*args, **kwargs):
        posts.append(kwargs["data"]["refresh_token"])
        return MockResponse(
            {"access_token": "successor-access", "refresh_token": "successor-refresh"}
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    result = oidc.refresh_credentials(server_url)

    assert posts == ["surviving-refresh"]
    assert result["access_token"] == "successor-access"


def test_refresh_lock_is_reentrant_across_independent_opens(tmp_path, monkeypatch):
    """The refresh lock genuinely serialises across independent file handles.

    ``try_acquire_refresh_lock``/``wait_for_refresh_lock`` open the lock file
    fresh each call (modeling separate OS processes) rather than sharing a
    handle -- confirms the lock actually contends with itself rather than
    being a no-op that always reports success.
    """
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"

    held = storage.try_acquire_refresh_lock(server_url)
    assert held is not None
    assert storage.try_acquire_refresh_lock(server_url) is None
    assert storage.wait_for_refresh_lock(server_url, timeout=0.2) is False

    storage.release_refresh_lock(held)
    assert storage.wait_for_refresh_lock(server_url, timeout=1) is True


def test_refresh_lock_path_differs_per_server(tmp_path, monkeypatch):
    """The refresh lock file is scoped per-server, not shared across servers.

    PR777-20: previously ``_refresh_lock_path()`` was derived purely from
    the config file path, so refreshing server A's tokens could serialise a
    concurrent command against a completely unrelated server B for up to
    ``REFRESH_LOCK_WAIT_SECONDS``, even though nothing about B's credentials
    is affected by A's refresh.
    """
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))

    path_a = storage._refresh_lock_path("https://a.example.org")
    path_b = storage._refresh_lock_path("https://b.example.org")

    assert path_a != path_b
    # Deterministic: the same server always maps to the same lock file.
    assert path_a == storage._refresh_lock_path("https://a.example.org")


def test_refresh_lock_does_not_block_a_different_server(tmp_path, monkeypatch):
    """Holding server A's refresh lock must not block acquiring server B's.

    Regression test for PR777-20, using the same waiter-thread pattern as
    ``test_loopback_callback_ignores_a_bare_request_and_waits_for_the_real_one``.
    """
    import threading

    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))

    server_a = "https://a.example.org"
    server_b = "https://b.example.org"

    held_a = storage.try_acquire_refresh_lock(server_a)
    assert held_a is not None
    try:
        result = {}

        def try_b():
            result["lock"] = storage.try_acquire_refresh_lock(server_b)

        waiter = threading.Thread(target=try_b)
        waiter.start()
        waiter.join(timeout=5)

        assert not waiter.is_alive()
        assert result["lock"] is not None
        storage.release_refresh_lock(result["lock"])
    finally:
        storage.release_refresh_lock(held_a)


METADATA = {
    "issuer": "https://issuer.example.org",
    "authorization_endpoint": "https://issuer.example.org/auth",
    "token_endpoint": "https://issuer.example.org/token",
    "device_authorization_endpoint": "https://issuer.example.org/device",
    "reana_cli_client_id": "reana-cli",
}


def test_discover_verifies_tls(monkeypatch):
    """Test OIDC discovery verifies TLS by default."""

    def fake_get(url, headers, timeout, allow_redirects, verify):
        assert url == ("https://reana.example.org/api/.well-known/openid-configuration")
        assert headers == {"User-Agent": f"reana-client/{__version__}"}
        assert timeout == 30
        assert verify is True
        return MockResponse(dict(METADATA))

    monkeypatch.setattr(oidc.requests, "get", fake_get)

    assert oidc.discover("https://reana.example.org") == METADATA


@pytest.mark.parametrize(
    "field",
    [
        "issuer",
        "authorization_endpoint",
        "token_endpoint",
        "device_authorization_endpoint",
        "revocation_endpoint",
    ],
)
@pytest.mark.parametrize(
    "url",
    [
        "http://issuer.example.org/path",
        "ftp://issuer.example.org/path",
        "issuer.example.org/path",
    ],
)
def test_discover_rejects_non_https_oidc_metadata(field, url, monkeypatch):
    """Relayed credential-bearing endpoints must independently require HTTPS."""
    metadata = {**METADATA, "revocation_endpoint": "https://issuer.example.org/revoke"}
    metadata[field] = url
    monkeypatch.setattr(
        oidc.requests, "get", lambda *args, **kwargs: MockResponse(metadata)
    )

    with pytest.raises(oidc.AuthenticationError, match=rf"{field}.*HTTPS"):
        oidc.discover("https://reana.example.org")


@pytest.mark.parametrize("status_code", [301, 302, 303, 307, 308])
def test_discover_rejects_redirect_response(status_code, monkeypatch):
    """Discovery refuses to follow a redirect rather than trusting its target."""

    def fake_get(url, headers, timeout, allow_redirects, verify):
        assert allow_redirects is False
        return MockResponse(
            {},
            status_code=status_code,
            headers={"location": "http://attacker.example.org/"},
        )

    monkeypatch.setattr(oidc.requests, "get", fake_get)

    with pytest.raises(oidc.AuthenticationError, match="redirect"):
        oidc.discover("https://reana.example.org")


def test_refresh_credentials_rejects_redirect_response(tmp_path, monkeypatch):
    """A redirected token-endpoint response must not be treated as a token grant.

    Regression test: ``requests`` follows 307/308 redirects by resending the
    original POST body -- including the refresh token -- to the redirect
    target. The refresh must instead refuse to follow it.
    """
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    upsert_server_entry(
        "https://reana.example.org",
        {
            "issuer": "https://issuer.example.org",
            "client_id": "reana-cli",
            "token_endpoint": "https://issuer.example.org/token",
            "refresh_token": "refresh-token",
        },
    )

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        assert allow_redirects is False
        return MockResponse(
            {},
            status_code=307,
            headers={"location": "http://attacker.example.org/token"},
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    with pytest.raises(oidc.AuthenticationError, match="redirect"):
        oidc.refresh_credentials("https://reana.example.org")


def test_discover_reports_network_failure_as_authentication_error(monkeypatch):
    """Connection failures should be concise CLI errors, not tracebacks."""
    monkeypatch.setattr(
        oidc.requests,
        "get",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            oidc.requests.ConnectionError("unavailable")
        ),
    )

    with pytest.raises(oidc.AuthenticationError, match="Could not connect"):
        oidc.discover("https://reana.example.org")


class NonJSONResponse(MockResponse):
    """Response double whose body is not JSON."""

    def json(self):
        """Fail like ``requests`` does on a non-JSON body."""
        raise ValueError("not json")


def _fake_discovery_404(ping_response):
    """Return a ``requests.get`` double: discovery 404s, ping gives a response."""

    def fake_get(url, headers, timeout, allow_redirects, verify):
        assert allow_redirects is False
        assert headers == {"User-Agent": f"reana-client/{__version__}"}
        if url.endswith(oidc.DISCOVERY_PATH):
            return MockResponse({}, ok=False, status_code=404)
        assert url == "https://reana.example.org/api/ping"
        if isinstance(ping_response, Exception):
            raise ping_response
        return ping_response

    return fake_get


def test_discover_404_explains_legacy_server(monkeypatch):
    """A released server answers ping without capabilities: name the fix."""
    monkeypatch.setattr(
        oidc.requests,
        "get",
        _fake_discovery_404(MockResponse({"message": "OK", "status": "200"})),
    )

    with pytest.raises(oidc.AuthenticationError) as excinfo:
        oidc.discover("https://reana.example.org")

    message = str(excinfo.value)
    assert "predates OIDC login" in message
    assert oidc.__version__ in message
    assert oidc.MINIMUM_SERVER_VERSION in message
    assert oidc.LEGACY_SERVER_CLIENT_REQUIREMENT in message
    assert "HTTP 404" not in message


@pytest.mark.parametrize("status_code", [400, 404, 426, 500, 502])
@pytest.mark.parametrize("as_json", [True, False])
def test_discover_error_shows_server_message(status_code, as_json, monkeypatch):
    """Show why a newer server refuses to start a login, e.g. to upgrade."""
    message = "This server needs reana-client 1.7 or newer."

    def fake_get(url, headers, timeout, allow_redirects, verify):
        if url.endswith(oidc.DISCOVERY_PATH) and not as_json:
            response = NonJSONResponse(None, ok=False, status_code=status_code)
            response.text = f"<html><h1>{message}</h1></html>"
            return response
        if url.endswith(oidc.DISCOVERY_PATH):
            return MockResponse({"message": message}, ok=False, status_code=status_code)
        return MockResponse({"message": "OK", "status": "200", "api_capabilities": []})

    monkeypatch.setattr(oidc.requests, "get", fake_get)

    with pytest.raises(oidc.AuthenticationError) as excinfo:
        oidc.discover("https://reana.example.org")

    assert f"HTTP {status_code}" in str(excinfo.value)
    assert message in str(excinfo.value)


def test_discover_404_on_current_server_reports_its_version(monkeypatch):
    """A server advertising capabilities is not legacy; report its version."""
    ping = {
        "message": "OK",
        "status": "200",
        "reana_server_version": "0.95.0",
        "api_capabilities": ["workflow-specification-bundles-v1"],
    }
    monkeypatch.setattr(oidc.requests, "get", _fake_discovery_404(MockResponse(ping)))

    with pytest.raises(oidc.AuthenticationError) as excinfo:
        oidc.discover("https://reana.example.org")

    message = str(excinfo.value)
    assert "HTTP 404" in message
    assert "version 0.95.0" in message
    assert "predates OIDC login" not in message


@pytest.mark.parametrize(
    "ping_response",
    [
        oidc.requests.ConnectionError("unavailable"),
        MockResponse({}, ok=False, status_code=404),
        NonJSONResponse("<html>not json</html>"),
        MockResponse({"unrelated": "service"}),
        MockResponse({"message": "OK"}),
        MockResponse({"message": "OK", "status": "up"}),
        MockResponse(
            {}, status_code=302, headers={"location": "https://sso.example.org/"}
        ),
        MockResponse({"message": "OK", "status": "200"}, status_code=300),
        MockResponse({"message": "OK", "status": "200"}, status_code=302),
    ],
)
def test_discover_404_on_non_reana_server_stays_generic(ping_response, monkeypatch):
    """Without a REANA ping, do not claim the server is a legacy release."""
    monkeypatch.setattr(oidc.requests, "get", _fake_discovery_404(ping_response))

    with pytest.raises(oidc.AuthenticationError) as excinfo:
        oidc.discover("https://reana.example.org")

    message = str(excinfo.value)
    assert "HTTP 404" in message
    assert "is a REANA server" in message
    assert "predates OIDC login" not in message


def test_discover_non_404_failure_does_not_ping(monkeypatch):
    """Only a missing discovery endpoint suggests a legacy server."""

    def fake_get(url, headers, timeout, allow_redirects, verify):
        assert url.endswith(oidc.DISCOVERY_PATH), "ping must not be called"
        return MockResponse({}, ok=False, status_code=503)

    monkeypatch.setattr(oidc.requests, "get", fake_get)

    with pytest.raises(oidc.AuthenticationError, match=r"HTTP 503$"):
        oidc.discover("https://reana.example.org")


def test_tls_verify_defaults_to_enabled(monkeypatch):
    """Test TLS verification is enabled when no override is set."""
    monkeypatch.delenv(config.CA_CERTS_ENV, raising=False)
    monkeypatch.delenv(config.TLS_VERIFY_ENV, raising=False)

    assert config.tls_verify() is True


@pytest.mark.parametrize("value", [True, False])
def test_tls_verify_uses_saved_choice(value, client_config):
    """Stored booleans determine verification for the selected server."""
    client_config(verify=value)
    assert config.tls_verify() is value


@pytest.mark.parametrize("value", ["false", 0, None, []])
def test_tls_verify_rejects_invalid_saved_values(value, client_config):
    """Invalid stored JSON settings fail before contacting the server."""
    client_config("https://reana.example.org", verify=value)
    with pytest.raises(ValueError, match="Invalid saved TLS"):
        oidc.discover("https://reana.example.org")


def test_tls_verify_uses_ca_bundle_over_saved_choice(client_config, monkeypatch):
    """A CA bundle takes precedence over a saved bypass."""
    client_config(verify=False)
    monkeypatch.setenv(config.CA_CERTS_ENV, "/etc/reana/ca.pem")
    assert config.tls_verify() == "/etc/reana/ca.pem"


def test_tls_verify_does_not_warn_when_disabled(
    monkeypatch, caplog, capsys, client_config
):
    """Commands do not warn about verification that the user disabled."""
    monkeypatch.delenv(config.CA_CERTS_ENV, raising=False)
    client_config("https://reana.example.org", verify=False)

    assert config.tls_verify_strict() is True
    assert config.tls_verify() is False
    assert config.tls_verify() is False
    assert not caplog.records
    assert capsys.readouterr() == ("", "")


def test_revocation_without_tls_verification_is_quiet(monkeypatch):
    """Revoking credentials does not print urllib3's insecure-request warning."""

    def post(*args, **kwargs):
        assert kwargs["verify"] is False
        warnings.warn("insecure", urllib3.exceptions.InsecureRequestWarning)
        return Mock(status_code=200)

    monkeypatch.setattr(oidc.requests, "post", post)
    entry = {
        "client_id": "reana-cli",
        "refresh_token": "refresh",
        "revocation_endpoint": "https://reana.example.org/revoke",
    }
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert (
            oidc.revoke_credentials("https://reana.example.org", entry, verify=False)
            is None
        )
    assert not caught


@pytest.mark.parametrize("ca_bundle", [None, "/etc/reana/ca.pem"])
def test_server_tls_override_keeps_identity_provider_verification(
    ca_bundle, monkeypatch, client_config
):
    """Apply the server override to discovery and retain strict IdP requests."""
    client_config("https://reana.example.org", verify=False)
    monkeypatch.delenv(config.CA_CERTS_ENV, raising=False)
    if ca_bundle:
        monkeypatch.setenv(config.CA_CERTS_ENV, ca_bundle)
    requests = []

    def record_request(url, **kwargs):
        requests.append((url, kwargs["verify"]))
        return MockResponse(dict(METADATA))

    monkeypatch.setattr(oidc.requests, "get", record_request)
    monkeypatch.setattr(oidc.requests, "post", record_request)
    metadata = oidc.discover("https://reana.example.org")
    pkce = oidc.generate_pkce_pair()
    oidc._start_device_authorization("https://reana.example.org", metadata, pkce)
    oidc._exchange_authorization_code(
        "https://reana.example.org", metadata, "code", pkce, "http://localhost"
    )

    assert requests == [
        (
            "https://reana.example.org/api/.well-known/openid-configuration",
            ca_bundle or False,
        ),
        (metadata["device_authorization_endpoint"], ca_bundle or True),
        (metadata["token_endpoint"], ca_bundle or True),
    ]


class FakeLoopbackServer:
    """Loopback HTTP server double exposing a no-op ``server_close``."""

    def server_close(self):
        """Match the HTTPServer interface used in the ``finally`` block."""


def test_loopback_callback_ignores_a_bare_request_and_waits_for_the_real_one():
    """A GET with no code/error must not pre-empt the real OAuth redirect.

    Any other local process reaching the loopback port during the login
    window (its port number is printed in the displayed authorization URL)
    could otherwise send a bare request first and end the wait loop before
    the real browser callback arrives -- a trivial local denial of service.
    Drives the real ``_CallbackHandler``/``_wait_for_callback`` machinery
    with real HTTP requests, not mocks.
    """
    import threading
    import urllib.error
    import urllib.request

    httpd, redirect_uri = oidc._start_callback_server()
    try:
        result = {}

        def wait():
            result["query"] = oidc._wait_for_callback(httpd, timeout=5)

        waiter = threading.Thread(target=wait)
        waiter.start()

        # A bare request from an unrelated local process: no code, no error.
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(redirect_uri, timeout=5)
        assert excinfo.value.code == 400

        # The real browser redirect arrives shortly after.
        real_response = urllib.request.urlopen(
            f"{redirect_uri}?code=real-code", timeout=5
        )
        assert real_response.status == 200

        waiter.join(timeout=5)
        assert not waiter.is_alive()
        assert result["query"] == {"code": "real-code"}
    finally:
        httpd.server_close()


def _free_loopback_port():
    """Return a loopback port that was free a moment ago."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((oidc.LOOPBACK_HOST, 0))
        return probe.getsockname()[1]


def test_start_callback_server_uses_explicit_port():
    """An explicit callback port pins the redirect URI's port.

    Some identity providers require the redirect URI to match the registered
    one exactly, so that a fixed port is used instead of the RFC 8252
    ephemeral-port default.
    """
    free_port = _free_loopback_port()
    httpd, redirect_uri = oidc._start_callback_server(callback_port=free_port)
    try:
        assert redirect_uri == (
            f"http://{oidc.LOOPBACK_HOST}:{free_port}{oidc.LOOPBACK_CALLBACK_PATH}"
        )
    finally:
        httpd.server_close()


def test_start_callback_server_reports_explicit_port_conflict():
    """A bind failure on an explicit port names the option in the error."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind((oidc.LOOPBACK_HOST, 0))
        blocker.listen(1)
        taken_port = blocker.getsockname()[1]
        with pytest.raises(oidc.AuthenticationError) as excinfo:
            oidc._start_callback_server(callback_port=taken_port)
    message = str(excinfo.value)
    assert f"fixed by {oidc.LOOPBACK_PORT_OPTION}" in message
    assert oidc.RETIRED_LOOPBACK_PORT_ENV not in message


@pytest.mark.parametrize("callback_port", [-1, 65536, 70000, "8899", 88.5, True])
def test_select_loopback_port_rejects_invalid_explicit_port(callback_port):
    """An invalid explicit port fails cleanly, not with a raw OverflowError.

    HTTPServer's own bind() raises OverflowError for a port outside
    0-65535, which is not an OSError subclass and so would otherwise skip
    the controlled AuthenticationError handling entirely.
    """
    with pytest.raises(oidc.AuthenticationError, match=oidc.LOOPBACK_PORT_OPTION):
        oidc._select_loopback_port(dict(METADATA), callback_port)


def test_start_callback_server_uses_server_advertised_port():
    """The port advertised by the REANA server is used without any override."""
    port = _free_loopback_port()
    httpd, redirect_uri = oidc._start_callback_server(
        {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: port}
    )
    try:
        assert redirect_uri == (
            f"http://{oidc.LOOPBACK_HOST}:{port}{oidc.LOOPBACK_CALLBACK_PATH}"
        )
        assert httpd.server_address[0] == oidc.LOOPBACK_HOST
    finally:
        httpd.server_close()


@pytest.mark.parametrize("metadata", [None, {}, dict(METADATA)])
def test_start_callback_server_defaults_to_ephemeral_port(metadata):
    """Servers not advertising a port keep the OS-assigned default."""
    assert oidc._select_loopback_port(metadata) == (0, None)
    httpd, redirect_uri = oidc._start_callback_server(metadata)
    try:
        assert httpd.server_address[1] != 0
        assert redirect_uri.endswith(
            f":{httpd.server_address[1]}{oidc.LOOPBACK_CALLBACK_PATH}"
        )
    finally:
        httpd.server_close()


def test_explicit_port_overrides_server_advertised_port():
    """An explicit callback port takes precedence over the advertised one."""
    port = _free_loopback_port()
    metadata = {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: 8899}
    assert oidc._select_loopback_port(metadata, port) == (
        port,
        oidc.LOOPBACK_PORT_OPTION,
    )


def test_explicit_zero_overrides_server_advertised_port():
    """An explicit ``0`` forces an OS-assigned port despite the advertised one."""
    import socket

    # Keep the advertised port occupied so that the OS cannot assign it.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind((oidc.LOOPBACK_HOST, 0))
        blocker.listen(1)
        blocker_port = blocker.getsockname()[1]
        metadata = {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: blocker_port}
        assert oidc._select_loopback_port(metadata, 0) == (0, None)
        httpd, _ = oidc._start_callback_server(metadata, 0)
        try:
            assert httpd.server_address[1] not in (0, blocker_port)
        finally:
            httpd.server_close()


@pytest.mark.parametrize(
    "advertised",
    ["8899", 8899.0, 88.5, None, True, False, 0, -1, 65536, [8899], {"port": 8899}],
)
def test_start_callback_server_rejects_invalid_advertised_port(advertised):
    """Selected malformed metadata is reported and never silently replaced."""
    metadata = {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: advertised}
    with pytest.raises(
        oidc.AuthenticationError, match=oidc.LOOPBACK_PORT_METADATA_FIELD
    ) as excinfo:
        oidc._start_callback_server(metadata)
    assert oidc.LOOPBACK_PORT_OPTION in str(excinfo.value)
    assert oidc.RETIRED_LOOPBACK_PORT_ENV not in str(excinfo.value)


@pytest.mark.parametrize("override", [0, 8898])
def test_valid_override_ignores_malformed_advertised_port(override):
    """Malformed unused metadata does not prevent a valid override."""
    metadata = {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: "not-a-port"}
    assert oidc._select_loopback_port(metadata, override)[0] == override


def test_start_callback_server_reports_advertised_port_conflict():
    """An occupied advertised port names its source and is not replaced."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind((oidc.LOOPBACK_HOST, 0))
        blocker.listen(1)
        taken_port = blocker.getsockname()[1]
        metadata = {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: taken_port}
        with pytest.raises(oidc.AuthenticationError) as excinfo:
            oidc._start_callback_server(metadata)
    message = str(excinfo.value)
    assert f"{oidc.LOOPBACK_HOST}:{taken_port}" in message
    assert "fixed by the REANA server" in message
    assert "--headless" in message
    assert "device-code grant" in message


def test_ephemeral_port_bind_failure_does_not_suggest_fixed_port(monkeypatch):
    """A failure on the OS-assigned default does not blame a fixed port."""

    def fail_bind(*args, **kwargs):
        raise OSError("no sockets left")

    monkeypatch.setattr(oidc, "HTTPServer", fail_bind)
    with pytest.raises(oidc.AuthenticationError) as excinfo:
        oidc._start_callback_server(dict(METADATA))
    assert "fixed by" not in str(excinfo.value)


@pytest.mark.parametrize("value", ["8899", "0", " 8899 ", "not-a-port"])
def test_browser_login_stops_while_retired_port_variable_is_set(monkeypatch, value):
    """A stale export gets migration guidance before any network request."""
    monkeypatch.setenv(oidc.RETIRED_LOOPBACK_PORT_ENV, value)
    monkeypatch.setattr(
        oidc, "discover", lambda server_url: pytest.fail("discovery was started")
    )
    for callback_port in (None, 0, 8899):
        with pytest.raises(oidc.AuthenticationError) as excinfo:
            oidc.login_with_loopback(
                "https://reana.example.org",
                lambda url: None,
                open_browser=lambda url: True,
                callback_port=callback_port,
            )
        message = str(excinfo.value)
        assert oidc.RETIRED_LOOPBACK_PORT_ENV in message
        assert "no longer a client input" in message
        assert "reana-client login --callback-port PORT" in message


@pytest.mark.parametrize("value", ["", "   ", "\t"])
def test_blank_retired_port_variable_counts_as_unset(monkeypatch, value):
    """Empty and whitespace-only values do not trigger migration guidance."""
    monkeypatch.setenv(oidc.RETIRED_LOOPBACK_PORT_ENV, value)
    oidc.check_retired_loopback_port_env()


def test_device_flow_ignores_callback_port_inputs(tmp_path, monkeypatch):
    """Device login reads neither the advertised port nor a stale export."""
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "reana-client.json"))
    monkeypatch.setenv(oidc.RETIRED_LOOPBACK_PORT_ENV, "8899")
    metadata = {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: "not-a-port"}
    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(metadata))
    monkeypatch.setattr(
        oidc,
        "_select_loopback_port",
        lambda *args, **kwargs: pytest.fail("device login selected a callback port"),
    )

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        if url == METADATA["device_authorization_endpoint"]:
            return MockResponse(
                {
                    "device_code": "device-code",
                    "user_code": "USER-CODE",
                    "verification_uri": "https://issuer.example.org/verify",
                    "expires_in": 600,
                    "interval": 1,
                }
            )
        return MockResponse(
            {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)
    monkeypatch.setattr(oidc.time, "sleep", lambda seconds: None)

    oidc.login_with_device_flow("https://reana.example.org", lambda response: None)

    assert get_server_entry("https://reana.example.org")["access_token"] == "access"


@pytest.mark.parametrize("explicit", [False, True])
def test_login_with_loopback_uses_one_redirect_uri_for_both_requests(
    tmp_path, monkeypatch, explicit
):
    """Authorisation and token exchange share the selected redirect URI."""
    import threading
    import urllib.request

    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "reana-client.json"))
    port = _free_loopback_port()
    expected_redirect_uri = (
        f"http://{oidc.LOOPBACK_HOST}:{port}{oidc.LOOPBACK_CALLBACK_PATH}"
    )
    if explicit:
        # The explicit port also bypasses invalid advertised metadata.
        metadata = {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: "not-a-port"}
    else:
        metadata = {**METADATA, oidc.LOOPBACK_PORT_METADATA_FIELD: port}
    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(metadata))
    captured = {}

    def fake_browser(authorization_url):
        params = parse_qs(urlparse(authorization_url).query)
        captured["authorization"] = params

        def redirect():
            urllib.request.urlopen(
                f"{params['redirect_uri'][0]}?code=auth-code"
                f"&state={params['state'][0]}",
                timeout=5,
            )

        threading.Thread(target=redirect, daemon=True).start()
        return True

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        captured["token"] = data
        return MockResponse(
            {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    oidc.login_with_loopback(
        "https://reana.example.org",
        lambda url: None,
        open_browser=fake_browser,
        timeout=10,
        callback_port=port if explicit else None,
    )

    assert captured["authorization"]["redirect_uri"] == [expected_redirect_uri]
    assert captured["authorization"]["code_challenge_method"] == ["S256"]
    assert captured["token"]["redirect_uri"] == expected_redirect_uri
    assert captured["token"]["code_verifier"]


def test_login_with_loopback_exchanges_code_with_pkce(tmp_path, monkeypatch):
    """Test the browser loopback flow exchanges the code using the verifier."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    redirect_uri = "http://127.0.0.1:5555/callback"
    captured = {}

    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(METADATA))
    monkeypatch.setattr(
        oidc,
        "_start_callback_server",
        lambda metadata=None, callback_port=None: (FakeLoopbackServer(), redirect_uri),
    )

    def fake_wait(httpd, timeout):
        query = parse_qs(urlparse(captured["url"]).query)
        return {"code": "auth-code", "state": query["state"][0]}

    monkeypatch.setattr(oidc, "_wait_for_callback", fake_wait)

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        assert url == METADATA["token_endpoint"]
        assert data["grant_type"] == "authorization_code"
        assert data["code"] == "auth-code"
        assert data["redirect_uri"] == redirect_uri
        assert data["code_verifier"]
        assert verify is True
        return MockResponse(
            {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    oidc.login_with_loopback(
        "https://reana.example.org",
        lambda url: captured.__setitem__("url", url),
        open_browser=lambda url: True,
    )

    params = parse_qs(urlparse(captured["url"]).query)
    assert params["response_type"] == ["code"]
    assert params["redirect_uri"] == [redirect_uri]
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"]
    assert params["scope"] == [oidc.DEFAULT_SCOPES]
    entry = get_server_entry("https://reana.example.org")
    assert entry["access_token"] == "access"
    assert entry["refresh_token"] == "refresh"


def test_login_accepts_access_token_without_refresh_token(tmp_path, monkeypatch):
    """Test issuers may return an access token without offline credentials."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))

    entry = oidc._store_token_response(
        "https://reana.example.org",
        METADATA,
        {"access_token": "access-only"},
    )

    assert entry["refresh_token"] is None
    assert oidc.get_access_token() == "access-only"


def test_login_with_loopback_rejects_state_mismatch(tmp_path, monkeypatch):
    """Test the loopback flow fails closed on a mismatched state (CSRF guard)."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))

    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(METADATA))
    monkeypatch.setattr(
        oidc,
        "_start_callback_server",
        lambda metadata=None, callback_port=None: (
            FakeLoopbackServer(),
            "http://127.0.0.1:5555/callback",
        ),
    )
    monkeypatch.setattr(
        oidc,
        "_wait_for_callback",
        lambda httpd, timeout: {"code": "auth-code", "state": "forged-state"},
    )

    def fail_post(url, data, timeout, verify):
        raise AssertionError("token endpoint must not be called on state mismatch")

    monkeypatch.setattr(oidc.requests, "post", fail_post)

    with pytest.raises(oidc.AuthenticationError, match="state parameter mismatch"):
        oidc.login_with_loopback(
            "https://reana.example.org",
            lambda url: None,
            open_browser=lambda url: True,
        )


def test_device_flow_stores_credentials_with_pkce(tmp_path, monkeypatch):
    """Test the headless device flow uses offline scope and PKCE."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    posts = []

    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(METADATA))

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        assert verify is True
        posts.append(data.copy())
        if url == METADATA["device_authorization_endpoint"]:
            assert data["scope"] == oidc.DEFAULT_SCOPES
            assert data["code_challenge"]
            assert data["code_challenge_method"] == "S256"
            return MockResponse(
                {
                    "device_code": "device-code",
                    "verification_uri": "https://issuer.example.org/device",
                    "user_code": "1234",
                    "interval": 0,
                    "expires_in": 600,
                }
            )
        assert data["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code"
        assert data["code_verifier"]
        return MockResponse(
            {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}
        )

    monkeypatch.setattr(oidc.requests, "post", fake_post)

    prompts = []
    oidc.login_with_device_flow(
        "https://reana.example.org",
        prompts.append,
        sleep=lambda interval: None,
    )

    assert prompts[0]["device_code"] == "device-code"
    assert get_server_entry("https://reana.example.org")["refresh_token"] == "refresh"


@pytest.mark.parametrize(
    "payload,error",
    [
        ({"expires_in": 600}, "valid code and expiry"),
        ({"device_code": "code", "expires_in": None}, "valid code and expiry"),
        (
            {
                "device_code": "code",
                "expires_in": 600,
                "verification_uri": "https://issuer.example.org/device",
                "user_code": "1234",
                "interval": "invalid",
            },
            "polling interval",
        ),
        (
            {"device_code": "code", "expires_in": 600},
            "usable verification prompt",
        ),
        (
            {
                "device_code": "code",
                "expires_in": 600,
                "verification_uri": "https://issuer.example.org/device",
            },
            "usable verification prompt",
        ),
        (
            {
                "device_code": "code",
                "expires_in": oidc.DEVICE_FLOW_MAX_SECONDS + 1,
                "verification_uri_complete": "https://issuer.example.org/device",
            },
            "valid code and expiry",
        ),
    ],
)
def test_device_flow_rejects_malformed_success_before_display(
    monkeypatch, payload, error
):
    """Malformed successful device responses stay in the controlled path."""
    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(METADATA))
    monkeypatch.setattr(oidc, "_start_device_authorization", lambda *args: payload)
    displayed = []

    with pytest.raises(oidc.AuthenticationError, match=error):
        oidc.login_with_device_flow(
            "https://reana.example.org",
            displayed.append,
            sleep=lambda interval: None,
        )

    assert displayed == []


@pytest.mark.parametrize("payload", [None, [], "token"])
def test_response_json_rejects_non_object_documents(payload):
    with pytest.raises(oidc.AuthenticationError, match="not an object"):
        oidc._response_json(MockResponse(payload))


@pytest.mark.parametrize(
    "field,value",
    [
        ("expires_in", None),
        ("expires_in", "invalid"),
        ("expires_in", -1),
        ("refresh_expires_in", []),
    ],
)
def test_store_token_response_rejects_malformed_expiry(monkeypatch, field, value):
    token_response = {"access_token": "access", field: value}
    monkeypatch.setattr(oidc, "upsert_server_entry", lambda *args, **kwargs: {})

    if value is None:
        # A missing/null optional expiry is valid; use a boolean to exercise
        # the malformed-value path without conflating it with omission.
        token_response[field] = True
    with pytest.raises(oidc.AuthenticationError, match=field):
        oidc._store_token_response(
            "https://reana.example.org", dict(METADATA), token_response
        )


def test_store_token_response_preserves_rotated_refresh_token_on_rejection(
    tmp_path, monkeypatch
):
    """A malformed response must not orphan its already-rotated refresh token."""
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "credentials.json"))
    server_url = "https://reana.example.org"
    upsert_server_entry(server_url, {"refresh_token": "old-refresh"})

    with pytest.raises(oidc.AuthenticationError, match="expires_in"):
        oidc._store_token_response(
            server_url,
            dict(METADATA),
            {
                "access_token": "rejected-access",
                "refresh_token": "rotated-refresh",
                "expires_in": True,
            },
            make_active=False,
        )

    entry = get_server_entry(server_url)
    assert entry["refresh_token"] == "rotated-refresh"
    assert entry.get("access_token") != "rejected-access"


SERVER_A = "https://a.example.org"
SERVER_B = "https://b.example.org"


def _seed_active_a_and_known_b():
    """Store credentials for A and B, leaving A as the active server."""
    upsert_server_entry(
        SERVER_B,
        {
            "issuer": METADATA["issuer"],
            "client_id": METADATA["reana_cli_client_id"],
            "token_endpoint": METADATA["token_endpoint"],
            "access_token": "b-access",
            "access_token_expires_at": "2999-01-01T00:00:00Z",
            "refresh_token": "b-refresh",
            "refresh_token_expires_at": "2999-01-01T00:00:00Z",
            "tls": {"verify": True},
        },
    )
    upsert_server_entry(SERVER_A, {"access_token": "a-access", "refresh_token": "a"})
    assert get_active_server() == SERVER_A


def _login_to_b(monkeypatch, flow, token_response, during_exchange=lambda: None):
    """Run a full login to B whose token endpoint answers ``token_response``."""
    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(METADATA))

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        if url == METADATA["device_authorization_endpoint"]:
            return MockResponse(
                {
                    "device_code": "device-code",
                    "verification_uri": "https://issuer.example.org/device",
                    "user_code": "1234",
                    "interval": 0,
                    "expires_in": 600,
                }
            )
        during_exchange()
        return MockResponse(token_response)

    monkeypatch.setattr(oidc.requests, "post", fake_post)
    if flow == "device":
        return oidc.login_with_device_flow(
            SERVER_B, lambda prompt: None, sleep=lambda interval: None
        )
    captured = {}
    monkeypatch.setattr(
        oidc,
        "_start_callback_server",
        lambda metadata=None, callback_port=None: (
            FakeLoopbackServer(),
            "http://127.0.0.1:5555/callback",
        ),
    )
    monkeypatch.setattr(
        oidc,
        "_wait_for_callback",
        lambda httpd, timeout: {
            "code": "auth-code",
            "state": parse_qs(urlparse(captured["url"]).query)["state"][0],
        },
    )
    return oidc.login_with_loopback(
        SERVER_B,
        lambda url: captured.__setitem__("url", url),
        open_browser=lambda url: True,
    )


@pytest.mark.parametrize("flow", ["loopback", "device"])
@pytest.mark.parametrize(
    "rejected,error,refresh_expiry_known",
    [
        ({"refresh_expires_in": 60}, "access token", True),
        ({"access_token": ""}, "access token", False),
        ({"access_token": "rejected-access", "expires_in": True}, "expires_in", False),
        (
            {"access_token": "rejected-access", "refresh_expires_in": "soon"},
            "refresh_expires_in",
            False,
        ),
    ],
)
def test_rejected_login_keeps_active_server_and_existing_entry(
    tmp_path, monkeypatch, flow, rejected, error, refresh_expiry_known
):
    """A failed login to B must not switch away from A nor degrade B's entry."""
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "credentials.json"))
    _seed_active_a_and_known_b()
    entry_a = get_server_entry(SERVER_A)
    entry_b = get_server_entry(SERVER_B)

    with pytest.raises(oidc.AuthenticationError, match=error):
        _login_to_b(monkeypatch, flow, {"refresh_token": "rotated", **rejected})

    assert get_active_server() == SERVER_A
    assert get_server_entry(SERVER_A) == entry_a
    recovered = get_server_entry(SERVER_B)
    assert recovered["refresh_token"] == "rotated"
    # The stored expiry belonged to the replaced refresh token.
    assert (recovered["refresh_token_expires_at"] is not None) is refresh_expiry_known
    assert recovered["refresh_token_expires_at"] != entry_b["refresh_token_expires_at"]
    for field in ("access_token", "access_token_expires_at", "tls"):
        assert recovered[field] == entry_b[field]
    # Concurrent refreshes started before the recovery write must lose.
    assert (
        recovered[storage.CREDENTIAL_EPOCH_FIELD]
        == entry_b[storage.CREDENTIAL_EPOCH_FIELD] + 1
    )


@pytest.mark.parametrize("flow", ["loopback", "device"])
@pytest.mark.parametrize(
    "rejected",
    [
        {},
        {"access_token": "rejected-access", "expires_in": -1},
        {"access_token": "rejected-access", "refresh_token": ["not", "a", "string"]},
    ],
)
def test_rejected_login_without_usable_refresh_token_changes_nothing(
    tmp_path, monkeypatch, flow, rejected
):
    """With nothing to recover, a failed login leaves the store untouched."""
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "credentials.json"))
    _seed_active_a_and_known_b()
    before = load_config()

    with pytest.raises(oidc.AuthenticationError):
        _login_to_b(monkeypatch, flow, rejected)

    assert load_config() == before


@pytest.mark.parametrize("flow", ["loopback", "device"])
def test_rejected_first_login_to_new_server_keeps_active_server(
    tmp_path, monkeypatch, flow
):
    """A failed first login to B keeps A active while retaining B's token."""
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "credentials.json"))
    upsert_server_entry(SERVER_A, {"access_token": "a-access"})

    with pytest.raises(oidc.AuthenticationError, match="access token"):
        _login_to_b(monkeypatch, flow, {"refresh_token": "rotated"})

    assert get_active_server() == SERVER_A
    recovered = get_server_entry(SERVER_B)
    assert recovered["refresh_token"] == "rotated"
    assert recovered["token_endpoint"] == METADATA["token_endpoint"]
    assert "access_token" not in recovered


@pytest.mark.parametrize("flow", ["loopback", "device"])
def test_successful_login_switches_active_server_only_after_validation(
    tmp_path, monkeypatch, flow
):
    """An accepted login to B makes B active, and not before its tokens arrive."""
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(tmp_path / "credentials.json"))
    _seed_active_a_and_known_b()
    active_during_exchange = []

    _login_to_b(
        monkeypatch,
        flow,
        {"access_token": "new-access", "refresh_token": "new", "expires_in": 3600},
        during_exchange=lambda: active_during_exchange.append(get_active_server()),
    )

    assert active_during_exchange == [SERVER_A]
    assert get_active_server() == SERVER_B
    entry = get_server_entry(SERVER_B)
    assert entry["access_token"] == "new-access"
    assert entry["refresh_token"] == "new"
    assert entry["tls"] == {"verify": True}


def test_device_flow_stops_at_local_expiry(monkeypatch):
    """A provider cannot keep device polling alive past ``expires_in``."""
    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(METADATA))
    token_endpoint_calls = []

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        if url == METADATA["device_authorization_endpoint"]:
            return MockResponse(
                {
                    "device_code": "device-code",
                    "verification_uri": "https://issuer.example.org/device",
                    "user_code": "1234",
                    "interval": 5,
                    "expires_in": 5,
                }
            )
        token_endpoint_calls.append(data)
        return MockResponse(
            {"error": "authorization_pending"}, ok=False, status_code=400
        )

    times = iter([0, 0, 5])
    monkeypatch.setattr(oidc.requests, "post", fake_post)

    with pytest.raises(oidc.AuthenticationError, match="Device login expired"):
        oidc.login_with_device_flow(
            "https://reana.example.org",
            lambda response: None,
            sleep=lambda interval: None,
            monotonic=lambda: next(times),
        )

    assert token_endpoint_calls == []


def test_device_flow_accepts_success_returned_after_local_expiry(monkeypatch):
    """A successful token response is accepted even if the poll crossed the deadline."""
    monkeypatch.setattr(oidc, "discover", lambda server_url: dict(METADATA))

    def fake_post(url, data, headers, timeout, allow_redirects, verify):
        if url == METADATA["device_authorization_endpoint"]:
            return MockResponse(
                {
                    "device_code": "device-code",
                    "verification_uri": "https://issuer.example.org/device",
                    "user_code": "1234",
                    "interval": 0,
                    "expires_in": 5,
                }
            )
        assert timeout == 1
        return MockResponse(
            {"access_token": "late-access", "refresh_token": "late-refresh"}
        )

    times = iter([0, 0, 4, 6])
    monkeypatch.setattr(oidc.requests, "post", fake_post)

    monkeypatch.setattr(
        oidc, "_store_token_response", lambda url, metadata, payload: payload
    )
    result = oidc.login_with_device_flow(
        "https://reana.example.org",
        lambda response: None,
        sleep=lambda interval: None,
        monotonic=lambda: next(times),
    )
    assert result["access_token"] == "late-access"


def test_get_access_token_rechecks_credentials_after_lock(tmp_path, monkeypatch):
    """A process waiting on refresh reuses the winner's access token."""
    config_path = tmp_path / "reana-client.json"
    server_url = "https://reana.example.org"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    upsert_server_entry(
        server_url,
        {
            "access_token": "old-access",
            "access_token_expires_at": oidc.format_timestamp(
                oidc.utcnow() + timedelta(seconds=10)
            ),
            "refresh_token": "old-refresh",
        },
    )

    class RefreshWinnerLock:
        """Simulate another process finishing while this one waits."""

        def __enter__(self):
            upsert_server_entry(
                server_url,
                {
                    "access_token": "winner-access",
                    "access_token_expires_at": oidc.format_timestamp(
                        oidc.utcnow() + timedelta(hours=1)
                    ),
                    "refresh_token": "winner-refresh",
                },
            )

        def __exit__(self, exc_type, exc_value, traceback):
            return False

    monkeypatch.setattr(oidc, "credential_store_lock", RefreshWinnerLock)
    monkeypatch.setattr(
        oidc.requests,
        "post",
        lambda *args, **kwargs: pytest.fail("refresh endpoint must not be called"),
    )

    assert oidc.get_access_token() == "winner-access"


def test_pkce_pair_uses_s256_challenge():
    """Test PKCE verifier/challenge generation."""
    pkce = oidc.generate_pkce_pair()

    assert len(pkce["code_verifier"]) >= 43
    assert pkce["code_challenge"]
    assert "=" not in pkce["code_challenge"]
    assert pkce["code_challenge_method"] == "S256"


def test_authorization_url_preserves_issuer_query_without_duplicate_oauth_values():
    """Issuer hints survive while client-controlled OAuth values win."""
    metadata = dict(METADATA)
    metadata["authorization_endpoint"] = (
        METADATA["authorization_endpoint"]
        + "?kc_idp_hint=institution&client_id=issuer-default"
    )

    authorization_url = oidc._build_authorization_url(
        metadata,
        "openid profile",
        {"code_challenge": "challenge", "code_challenge_method": "S256"},
        "state",
        "http://127.0.0.1:1234/callback",
    )

    parameters = parse_qs(urlparse(authorization_url).query)
    assert parameters["kc_idp_hint"] == ["institution"]
    assert parameters["client_id"] == [METADATA["reana_cli_client_id"]]


def test_acquire_file_lock_times_out_instead_of_blocking_forever(tmp_path, caplog):
    """PR777-09: a wedged lock holder must produce a bounded, loud failure.

    Regression test for the general credential-store lock primitive
    (distinct from the refresh-specific lock covered by PR777-20 above):
    previously POSIX blocked forever on ``fcntl.flock(LOCK_EX)`` with no
    timeout and no message, and Windows silently swallowed the ``OSError``
    from a contended ``msvcrt.locking`` and proceeded as if it had acquired
    the lock. ``_acquire_file_lock`` now polls the same non-blocking
    primitive on both platforms and must raise within a short, bounded
    ``timeout`` instead of hanging, logging a "waiting" message first.
    """
    lock_path = tmp_path / "test.lock"
    holder = open(lock_path, "a+", encoding="utf-8")
    storage._acquire_file_lock(holder)  # uncontended: succeeds immediately.

    contender = open(lock_path, "a+", encoding="utf-8")
    try:
        start = time.monotonic()
        with caplog.at_level(logging.WARNING, logger="reana_client.auth.storage"):
            with pytest.raises(storage.CredentialStoreError, match="credential lock"):
                storage._acquire_file_lock(contender, timeout=0.3)
        elapsed = time.monotonic() - start

        # Bounded: never blocks anywhere near forever.
        assert elapsed < 5
        assert any(
            "Waiting for credential lock" in record.message for record in caplog.records
        )
    finally:
        storage._release_file_lock(holder)
        holder.close()
        contender.close()


def test_acquire_file_lock_succeeds_after_a_bounded_wait_once_released(tmp_path):
    """A contended lock that clears before the timeout is acquired, not lost.

    Complements the timeout test above: the bounded retry loop must not
    just fail fast on first contention -- it must keep polling and succeed
    once the holder releases, as long as that happens within ``timeout``.
    """
    import threading

    lock_path = tmp_path / "test.lock"
    holder = open(lock_path, "a+", encoding="utf-8")
    storage._acquire_file_lock(holder)

    def release_after_delay():
        time.sleep(0.2)
        storage._release_file_lock(holder)
        holder.close()

    releaser = threading.Thread(target=release_after_delay)
    releaser.start()

    contender = open(lock_path, "a+", encoding="utf-8")
    try:
        start = time.monotonic()
        storage._acquire_file_lock(contender, timeout=5)
        elapsed = time.monotonic() - start

        # Actually waited for the release rather than failing immediately,
        # but nowhere near the full timeout.
        assert 0.15 < elapsed < 4
    finally:
        storage._release_file_lock(contender)
        contender.close()
        releaser.join(timeout=5)


def test_credential_store_lock_refuses_to_follow_a_symlink(tmp_path, monkeypatch):
    """A pre-created symlink at the lock path must not be followed.

    A predictable lock path in a shared directory would otherwise let a
    local attacker pre-create it as a symlink, forcing every lock
    acquisition to stall against (or chmod) an unrelated file.
    """
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    outside_target = tmp_path / "outside-target"
    outside_target.write_text("not a lock file")
    lock_path = tmp_path / "reana-client.json.lock"
    lock_path.symlink_to(outside_target)

    with pytest.raises((OSError, storage.CredentialStoreError)):
        with storage.credential_store_lock():
            pass


def test_lock_file_rejects_symlink_without_o_nofollow(tmp_path, monkeypatch):
    """The post-open identity check protects platforms without O_NOFOLLOW."""
    outside_target = tmp_path / "outside-target"
    outside_target.write_text("not a lock file")
    lock_path = tmp_path / "credential.lock"
    lock_path.symlink_to(outside_target)
    monkeypatch.delattr(storage.os, "O_NOFOLLOW", raising=False)

    with pytest.raises(storage.CredentialStoreError, match="not a regular file"):
        storage._open_lock_file_safely(str(lock_path))


def test_refresh_lock_file_refuses_to_follow_a_symlink(tmp_path, monkeypatch):
    """The refresh lock must not follow a pre-created symlink either."""
    config_path = tmp_path / "reana-client.json"
    monkeypatch.setenv("REANA_CLIENT_CONFIG", str(config_path))
    server_url = "https://reana.example.org"
    outside_target = tmp_path / "outside-target"
    outside_target.write_text("not a lock file")
    lock_path = storage._refresh_lock_path(server_url)
    os.symlink(outside_target, lock_path)

    with pytest.raises((OSError, storage.CredentialStoreError)):
        storage.try_acquire_refresh_lock(server_url)


def test_tls_verify_strict_ignores_saved_bypass(monkeypatch, client_config):
    """The server TLS override must not disable IdP certificate verification."""
    client_config(verify=False)
    monkeypatch.delenv(config.CA_CERTS_ENV, raising=False)

    assert config.tls_verify_strict() is True


def test_tls_verify_strict_still_honours_a_custom_ca_bundle(
    monkeypatch, tmp_path, client_config
):
    """A custom CA bundle is an explicit trust anchor, not a bypass."""
    ca_path = tmp_path / "ca.pem"
    ca_path.write_text("not a real certificate")
    monkeypatch.setenv(config.CA_CERTS_ENV, str(ca_path))
    client_config("https://reana.example.org", verify=False)

    assert config.tls_verify_strict() == str(ca_path)


_REQUESTED_AUDIENCE_CASES = (
    pytest.param({}, id="missing"),
    pytest.param({"reana_requested_audience": None}, id="null"),
    pytest.param({"reana_requested_audience": ""}, id="empty"),
    pytest.param({"reana_requested_audience": "reana"}, id="configured"),
)


@pytest.mark.parametrize("audience_metadata", _REQUESTED_AUDIENCE_CASES)
@pytest.mark.parametrize("legacy_query", (False, True))
def test_authorization_url_uses_requested_audience(audience_metadata, legacy_query):
    """Explicit audience replaces legacy values; unset preserves issuer hints."""
    metadata = {**METADATA, **audience_metadata}
    query = "?hint=first&hint=second&blank="
    if legacy_query:
        query += "&audience=legacy&audience=older"
    metadata["authorization_endpoint"] += query

    url = oidc._build_authorization_url(
        metadata,
        "openid",
        oidc.generate_pkce_pair(),
        "state",
        "http://127.0.0.1:1234/callback",
    )

    parameters = parse_qs(urlparse(url).query, keep_blank_values=True)
    expected_audience = (
        ["reana"]
        if audience_metadata.get("reana_requested_audience")
        else (["legacy", "older"] if legacy_query else None)
    )
    assert parameters.get("audience") == expected_audience
    assert parameters["hint"] == ["first", "second"]
    assert parameters["blank"] == [""]


@pytest.mark.parametrize("audience_metadata", _REQUESTED_AUDIENCE_CASES)
@pytest.mark.parametrize("flow", ("code", "device"))
def test_login_post_sends_requested_audience_in_form(
    monkeypatch, audience_metadata, flow
):
    """Audience belongs in the form while existing endpoint queries survive."""
    metadata = {**METADATA, **audience_metadata}
    pkce = oidc.generate_pkce_pair()
    field = "token_endpoint" if flow == "code" else "device_authorization_endpoint"
    metadata[field] += "?audience=legacy&hint=first&hint=second&blank="
    calls = []
    monkeypatch.setattr(
        oidc.requests,
        "post",
        lambda url, **kwargs: calls.append((url, kwargs)) or MockResponse({}),
    )
    if flow == "code":
        oidc._exchange_authorization_code(
            "https://reana.example.org",
            metadata,
            "code",
            pkce,
            "http://127.0.0.1:1234/callback",
        )
        expected = {
            "grant_type": "authorization_code",
            "code": "code",
            "client_id": "reana-cli",
            "code_verifier": pkce["code_verifier"],
            "redirect_uri": "http://127.0.0.1:1234/callback",
        }
    else:
        oidc._start_device_authorization("https://reana.example.org", metadata, pkce)
        expected = {
            "client_id": "reana-cli",
            "scope": oidc.DEFAULT_SCOPES,
            "code_challenge": pkce["code_challenge"],
            "code_challenge_method": "S256",
        }
    if audience_metadata.get("reana_requested_audience"):
        expected["audience"] = "reana"
    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == metadata[field]
    assert kwargs["data"] == expected
    assert "params" not in kwargs
    assert kwargs["allow_redirects"] is False
    assert kwargs["verify"] is True


@pytest.mark.parametrize("audience_metadata", _REQUESTED_AUDIENCE_CASES)
def test_device_polling_keeps_requested_audience(monkeypatch, audience_metadata):
    """Every poll carries the audience, including pending and slow-down retries."""
    metadata = {**METADATA, **audience_metadata}
    metadata["token_endpoint"] += "?audience=legacy&hint=first&hint=second&blank="
    pkce = oidc.generate_pkce_pair()
    monkeypatch.setattr(oidc, "discover", lambda server: metadata)
    monkeypatch.setattr(oidc, "generate_pkce_pair", lambda: pkce)
    monkeypatch.setattr(
        oidc,
        "_start_device_authorization",
        lambda *args: {
            "device_code": "device",
            "expires_in": 600,
            "interval": 1,
            "verification_uri_complete": "https://issuer.example.org/verify?code=ABCD",
        },
    )
    replies = iter(
        (
            MockResponse({"error": "authorization_pending"}, ok=False),
            MockResponse({"error": "slow_down"}, ok=False),
            MockResponse({"access_token": "access", "refresh_token": "refresh"}),
        )
    )
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return next(replies)

    monkeypatch.setattr(oidc.requests, "post", fake_post)
    oidc.login_with_device_flow(
        "https://reana.example.org",
        lambda response: None,
        sleep=lambda seconds: None,
    )

    expected = {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "client_id": "reana-cli",
        "device_code": "device",
        "code_verifier": pkce["code_verifier"],
    }
    if audience_metadata.get("reana_requested_audience"):
        expected["audience"] = "reana"
    assert len(calls) == 3
    for url, kwargs in calls:
        assert url == metadata["token_endpoint"]
        assert kwargs["data"] == expected
        assert "params" not in kwargs


@pytest.mark.parametrize("audience_metadata", _REQUESTED_AUDIENCE_CASES)
def test_requested_audience_survives_refresh_in_fresh_process(
    monkeypatch, audience_metadata
):
    """Refresh reloads login metadata from disk without contacting discovery."""
    metadata = {**METADATA, **audience_metadata}
    metadata["token_endpoint"] += "?audience=legacy&hint=first&hint=second&blank="
    server = "https://reana.example.org"
    oidc._store_token_response(
        server,
        metadata,
        {"access_token": "access", "refresh_token": "refresh"},
    )
    script = """
import json
from types import SimpleNamespace
from reana_client.auth import oidc
calls = []
def fake_post(url, **kwargs):
    calls.append({"url": url, **kwargs})
    return SimpleNamespace(ok=True, is_redirect=False, json=lambda: {
        "access_token": "new-access", "refresh_token": "new-refresh"
    })
def no_discovery(*args):
    raise AssertionError("refresh must use the saved audience")
oidc.requests.post = fake_post
oidc.discover = no_discovery
entry = oidc.refresh_credentials("https://reana.example.org")
print(json.dumps({"calls": calls, "entry": entry}))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    refreshed = json.loads(result.stdout)
    assert len(refreshed["calls"]) == 1
    request = refreshed["calls"][0]
    expected = {
        "grant_type": "refresh_token",
        "client_id": "reana-cli",
        "refresh_token": "refresh",
    }
    if audience_metadata.get("reana_requested_audience"):
        expected["audience"] = "reana"
    assert request["url"] == metadata["token_endpoint"]
    assert request["data"] == expected
    assert "params" not in request
    assert refreshed["entry"]["refresh_token"] == "new-refresh"
    assert get_server_entry(server).get("requested_audience") == audience_metadata.get(
        "reana_requested_audience"
    )


@pytest.mark.parametrize("audience_metadata", _REQUESTED_AUDIENCE_CASES)
def test_new_login_replaces_saved_requested_audience(audience_metadata):
    """A previous login's audience cannot leak into a newly configured login."""
    server = "https://reana.example.org"
    upsert_server_entry(server, {"requested_audience": "old-audience"})

    oidc._store_token_response(
        server,
        {**METADATA, **audience_metadata},
        {"access_token": "access", "refresh_token": "refresh"},
    )

    assert get_server_entry(server).get("requested_audience") == audience_metadata.get(
        "reana_requested_audience"
    )


@pytest.mark.parametrize("value", (False, 0, ["reana"], {"audience": "reana"}))
def test_discover_rejects_malformed_requested_audience(monkeypatch, value):
    """A list or other wrong type must not become repeated form parameters."""
    monkeypatch.setattr(
        oidc.requests,
        "get",
        lambda *args, **kwargs: MockResponse(
            {
                **METADATA,
                "reana_requested_audience": value,
            }
        ),
    )
    with pytest.raises(oidc.AuthenticationError, match="reana_requested_audience"):
        oidc.discover("https://reana.example.org")


def test_rejected_token_response_keeps_audience_with_rotated_refresh_token():
    """Recovery credentials still need their matching audience on the next refresh."""
    server = "https://reana.example.org"
    with pytest.raises(oidc.AuthenticationError, match="expires_in"):
        oidc._store_token_response(
            server,
            {**METADATA, "reana_requested_audience": "reana"},
            {"access_token": "access", "refresh_token": "rotated", "expires_in": -1},
        )
    entry = get_server_entry(server)
    assert entry["refresh_token"] == "rotated"
    assert entry.get("requested_audience") == "reana"
