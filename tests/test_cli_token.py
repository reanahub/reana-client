# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client token command tests."""

from datetime import timedelta
from unittest.mock import Mock

import pytest

from reana_client.auth import oidc
from reana_client.auth.storage import upsert_server_entry
from reana_client.cli import cli

SERVER = "https://reana.example.org"


@pytest.fixture()
def run_token(capsys):
    """Run the ``token`` command and keep its output streams separate."""

    def run(*arguments):
        with pytest.raises(SystemExit) as error:
            cli.main(["token", *arguments], prog_name="reana-client")
        captured = capsys.readouterr()
        return error.value.code, captured.out, captured.err

    return run


@pytest.fixture()
def token_endpoint(monkeypatch):
    """Answer refresh requests with a new access token."""
    response = Mock(ok=True, status_code=200, is_redirect=False)
    response.json.return_value = {
        "access_token": "fresh.access.token",
        "refresh_token": "rotated-refresh",
        "token_type": "Bearer",
        "expires_in": 300,
    }
    post = Mock(return_value=response)
    monkeypatch.setattr(oidc.requests, "post", post)
    return post


def save_login(expires_in):
    """Save a login whose access token expires in the given number of seconds."""
    expires_at = oidc.utcnow() + timedelta(seconds=expires_in)
    upsert_server_entry(
        SERVER,
        {
            "issuer": "https://iam.example.org",
            "client_id": "reana-client",
            "token_endpoint": "https://iam.example.org/token",
            "access_token": "saved.access.token",
            "access_token_expires_at": oidc.format_timestamp(expires_at),
            "refresh_token": "saved-refresh",
        },
    )


def test_token_prints_only_saved_token(run_token):
    """The output can be used directly in a command substitution."""
    save_login(expires_in=3600)
    assert run_token() == (0, "saved.access.token\n", "")


def test_token_refreshes_expired_token(run_token, token_endpoint):
    """An expired saved token is refreshed before it is printed."""
    save_login(expires_in=-10)
    assert run_token() == (0, "fresh.access.token\n", "")
    assert run_token() == (0, "fresh.access.token\n", "")
    token_endpoint.assert_called_once()


def test_token_prefers_explicit_token(run_token, monkeypatch):
    """The printed token is the one that the other commands would use."""
    save_login(expires_in=3600)
    monkeypatch.setenv("REANA_ACCESS_TOKEN", "environment.access.token")
    assert run_token() == (0, "environment.access.token\n", "")
    assert run_token("-t", "option.access.token") == (0, "option.access.token\n", "")


@pytest.mark.parametrize(
    ("saved_server", "message"),
    [
        (None, "No REANA server is configured"),
        (SERVER, "reana-client login"),
    ],
)
def test_token_without_login_fails(run_token, saved_server, message):
    """Errors go to the standard error, so that they are not used as a token."""
    if saved_server:
        upsert_server_entry(saved_server, {"tls": {"verify": True}})
    exit_code, stdout, stderr = run_token()
    assert exit_code == 1
    assert stdout == ""
    assert message in stderr


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ([], "fresh.access.token"),
        (["-t", "option.access.token"], "option.access.token"),
    ],
)
def test_token_is_not_logged(run_token, token_endpoint, caplog, arguments, expected):
    """Debug messages reveal neither the printed token nor the saved ones."""
    save_login(expires_in=-10)
    with caplog.at_level("DEBUG"):
        exit_code, stdout, stderr = run_token(*arguments)
    assert (exit_code, stdout) == (0, expected + "\n")
    for secret in (expected, "saved.access.token", "saved-refresh", "rotated-refresh"):
        assert secret not in stderr + caplog.text
