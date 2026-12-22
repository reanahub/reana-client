# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""Tests of replies that newer REANA servers may send."""

import json

import pytest
import requests
from click.testing import CliRunner

from reana_client.api.utils import SERVER_MESSAGE_EXCERPT_LENGTH, server_message
from reana_client.cli import cli

SERVER = "https://reana.example.org"
UPGRADE_MESSAGE = "This server needs reana-client 1.7 or newer for this command."


def _response(status_code, reason, body, content_type="application/json"):
    """Return a reply of the server."""
    response = requests.Response()
    response.status_code = status_code
    response.reason = reason
    response.headers["Content-Type"] = content_type
    # As requests does for replies that it receives.
    response.encoding = requests.utils.get_encoding_from_headers(response.headers)
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return response


def _server(error_reply, ok_replies=None, ping_reply=None):
    """Fake a server that answers ``ping`` normally and everything else with ``error_reply``."""
    ok_replies = ok_replies or {}

    def send(session, request, **kwargs):
        path = request.path_url.split("?")[0]
        if path == "/api/ping":
            if ping_reply:
                return ping_reply()
            return _response(
                200,
                "OK",
                {
                    "message": "OK",
                    "status": "200",
                    "reana_server_version": "1.7.19",
                    "api_capabilities": ["workflow-specification-bundles-v1"],
                },
            )
        if path in ok_replies:
            return _response(200, "OK", ok_replies[path])
        return error_reply()

    return send


@pytest.mark.parametrize(
    "response, expected",
    [
        (_response(426, "Upgrade Required", {"message": "Upgrade."}), "Upgrade."),
        (_response(400, "Bad Request", {"code": 7}), '400 Bad Request: {"code": 7}'),
        (
            _response(400, "Bad Request", {"message": " "}),
            '400 Bad Request: {"message": " "}',
        ),
        (_response(400, "Bad Request", ["message"]), '400 Bad Request: ["message"]'),
        (
            _response(
                502,
                "Bad Gateway",
                b"<html><body><h1>502 Bad Gateway</h1>\n<hr>nginx</body></html>",
                "text/html",
            ),
            "502 Bad Gateway: 502 Bad Gateway nginx",
        ),
        (
            _response(503, "Service Unavailable", b"", "text/plain"),
            "503 Service Unavailable",
        ),
        (
            _response(500, "", b"down\x00\x1b[31m now", "text/plain; charset=utf-8"),
            "500: down [31m now",
        ),
    ],
)
def testserver_message(response, expected):
    """Show the server's message, or else the status and the text of the reply."""
    assert server_message(response) == expected


@pytest.mark.parametrize(
    "body", [{"message": " "}, {"message": 404}, {"error": "x"}, "<html>", None]
)
def test_ping_keeps_its_advice_without_a_server_message(
    body, client_config, monkeypatch
):
    """Say that the server is not a REANA server if it does not explain itself."""
    env = client_config(SERVER)
    reply = _response(404, "Not Found", body if body is not None else b"")
    monkeypatch.setattr(
        "requests.Session.send", _server(lambda: reply, ping_reply=lambda: reply)
    )

    result = CliRunner(env=env).invoke(cli, ["ping", "-t", "synthetic.jwt.token"])

    assert "INVALID SERVER" in result.output


def test_server_message_is_short():
    """Show only the beginning of a long reply."""
    message = server_message(_response(500, "Error", b"x" * 10000, "text/plain"))
    assert message == "500 Error: {}...".format("x" * SERVER_MESSAGE_EXCERPT_LENGTH)


@pytest.mark.parametrize(
    "command",
    [
        ["ping"],
        ["list"],
        ["create", "-w", "wf"],
        ["validate"],
        ["status", "-w", "wf"],
        ["upload", "-w", "wf", "input.txt"],
        ["download", "-w", "wf", "input.txt"],
        ["quota-show", "--resource", "disk"],
        ["secrets-list"],
        ["secrets-delete", "SECRET"],
    ],
)
def test_undeclared_status_showsserver_message(
    command, client_config, monkeypatch, tmp_path
):
    """Show the server's message for statuses that the specification does not declare."""
    env = client_config(SERVER)
    (tmp_path / "reana.yaml").write_text(
        "inputs:\n  files: [input.txt]\n"
        "workflow:\n  type: serial\n  specification:\n"
        "    steps:\n      - commands: [cat input.txt]\n"
    )
    (tmp_path / "input.txt").write_text("input")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "requests.Session.send",
        _server(
            lambda: _response(426, "Upgrade Required", {"message": UPGRADE_MESSAGE})
        ),
    )

    result = CliRunner(env=env).invoke(cli, command + ["-t", "synthetic.jwt.token"])

    assert result.exit_code == 1, result.output
    assert UPGRADE_MESSAGE in result.output


def test_unknown_values_in_replies_are_accepted(client_config, monkeypatch):
    """Show replies with values that the bundled specification does not know."""
    env = client_config(SERVER)
    secrets = [
        {"name": "TOKEN", "type": "env"},
        {"name": "VAULT_ROLE", "type": "vault", "expires": "2030-01-01"},
    ]
    monkeypatch.setattr(
        "requests.Session.send", _server(lambda: None, {"/api/secrets": secrets})
    )

    result = CliRunner(env=env).invoke(
        cli, ["secrets-list", "-t", "synthetic.jwt.token"]
    )

    assert result.exit_code == 0, result.output
    assert "VAULT_ROLE" in result.output
    assert "vault" in result.output


@pytest.mark.parametrize(
    "command",
    [
        ["create", "-w", "wf"],
        ["validate"],
        ["run", "-w", "wf"],
        ["restart", "-w", "wf", "-f", "reana.yaml"],
    ],
)
def test_failed_capability_check_shows_server_message(
    command, client_config, monkeypatch, tmp_path
):
    """Show the server's message when the server refuses even the capability check."""
    env = client_config(SERVER)
    (tmp_path / "reana.yaml").write_text("workflow:\n  type: serial\n")
    monkeypatch.chdir(tmp_path)

    def reply():
        return _response(400, "Bad Request", {"message": UPGRADE_MESSAGE})

    monkeypatch.setattr("requests.Session.send", _server(reply, ping_reply=reply))

    result = CliRunner(env=env).invoke(cli, command + ["-t", "synthetic.jwt.token"])

    assert result.exit_code == 1, result.output
    assert UPGRADE_MESSAGE in result.output


@pytest.mark.parametrize("valid", ["false", "unknown", None, 1])
def test_validation_report_needs_a_boolean_verdict(
    valid, client_config, monkeypatch, tmp_path
):
    """Never take a validation report with an unknown verdict for a valid one."""
    env = client_config(SERVER)
    (tmp_path / "reana.yaml").write_text("workflow:\n  type: serial\n")
    monkeypatch.chdir(tmp_path)
    report = {"valid": valid, "errors": [], "warnings": []}
    monkeypatch.setattr(
        "requests.Session.send",
        _server(lambda: None, {"/api/workflows/validate": report}),
    )

    result = CliRunner(env=env).invoke(cli, ["validate", "-t", "synthetic.jwt.token"])

    assert result.exit_code == 1, result.output
    assert "unexpected validation report" in result.output
    assert "Valid REANA specification file" not in result.output


def test_existing_secret_shows_server_message(client_config, monkeypatch):
    """Say which secret already exists, as the server does."""
    env = client_config(SERVER)
    message = "Operation cancelled. Secret TOKEN already exists."
    monkeypatch.setattr(
        "requests.Session.send",
        _server(lambda: _response(409, "Conflict", {"message": message})),
    )

    result = CliRunner(env=env).invoke(
        cli, ["secrets-add", "--env", "TOKEN=x", "-t", "synthetic.jwt.token"]
    )

    assert result.exit_code == 1, result.output
    assert message in result.output
    assert "--overwrite" in result.output


@pytest.mark.parametrize(
    "reply, expected",
    [
        (
            _response(404, "Not Found", ["SECRET"]),
            "Secrets SECRET do not exist. Nothing was deleted",
        ),
        (_response(404, "Not Found", {"message": UPGRADE_MESSAGE}), UPGRADE_MESSAGE),
        (
            _response(404, "Not Found", b"<h1>No such page</h1>", "text/html"),
            "404 Not Found: No such page",
        ),
        (
            _response(404, "Not Found", [{"name": "SECRET"}]),
            '404 Not Found: [{"name": "SECRET"}]',
        ),
        (_response(404, "Not Found", [None]), "404 Not Found: [null]"),
        (_response(404, "Not Found", []), "404 Not Found: []"),
    ],
)
def test_missing_secrets_need_a_list_of_names(
    reply, expected, client_config, monkeypatch
):
    """Name missing secrets only when the server lists them."""
    env = client_config(SERVER)
    monkeypatch.setattr("requests.Session.send", _server(lambda: reply))

    result = CliRunner(env=env).invoke(
        cli, ["secrets-delete", "SECRET", "-t", "synthetic.jwt.token"]
    )

    assert result.exit_code == 1, result.output
    assert expected in result.output
    assert "Expected list" not in result.output
