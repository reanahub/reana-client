# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""Tests for refreshing the saved login while a command is running."""

import base64
import json
from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
from click.testing import CliRunner

from reana_client.api import client as api
from reana_client.auth import oidc
from reana_client.auth.command_login import current_access_token, remember_login
from reana_client.auth.storage import upsert_server_entry
from reana_client.cli import cli
from reana_client.cli.cwl_runner import cwl_runner
from reana_client.config import connection_scope

SERVER = "https://reana.example.org"
ISSUER = "https://iam.example.org"


def make_jwt(**claims):
    """Return an unsigned token with the given claims."""
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"header.{payload.rstrip('=')}.signature"


class FakeBackend:
    """REANA server and identity provider sharing one adjustable clock."""

    def __init__(self, token_lifetime):
        """Start the clock and choose how long the access tokens live."""
        self.token_lifetime = token_lifetime
        self.started_at = oidc.utcnow()
        self.elapsed = 0
        self.client_clock_error = 0
        self.tells_issue_time = True
        self.refreshes = 0
        self.failure = None
        self.issued = {}
        self.requests = []
        self.statuses = ["running"] * 200 + ["finished"]

    def now(self):
        """Return the current time of the adjustable clock."""
        return self.started_at + timedelta(seconds=self.elapsed)

    def client_now(self):
        """Return the current time as seen by the client."""
        return self.now() + timedelta(seconds=self.client_clock_error)

    def issue_token(self, user):
        """Issue an access token that expires after the chosen lifetime."""
        expires_at = self.now() + timedelta(seconds=self.token_lifetime)
        number = len(self.issued)
        claims = {"iss": ISSUER, "sub": user, "exp": expires_at.timestamp()}
        if self.tells_issue_time:
            claims["iat"] = self.now().timestamp()
        token = make_jwt(number=number, **claims)
        self.issued[token] = (user, expires_at)
        return token, expires_at

    def login(self, user="jane"):
        """Save a new login, as the ``login`` command does."""
        token, _ = self.issue_token(user)
        expires_at = self.client_now() + timedelta(seconds=self.token_lifetime)
        upsert_server_entry(
            SERVER,
            {
                "issuer": ISSUER,
                "client_id": "reana-client",
                "token_endpoint": ISSUER + "/token",
                "access_token": token,
                "access_token_expires_at": oidc.format_timestamp(expires_at),
                "refresh_token": user,
            },
        )
        return token

    def users(self):
        """Return the users on whose behalf requests were made."""
        return {self.issued[token][0] for _, token in self.requests}

    def sleep(self, seconds):
        """Advance the clock instead of waiting."""
        self.elapsed += seconds

    def authenticate(self, operation, headers):
        """Accept a request only if its token has not expired yet."""
        token = headers["Authorization"][len("Bearer ") :]
        self.requests.append((operation, token))
        if token not in self.issued or self.issued[token][1] <= self.now():
            raise Exception("Invalid access token.")

    def post(self, url, **kwargs):
        """Serve token refreshes and file uploads."""
        response = Mock(ok=True, status_code=200, is_redirect=False)
        if url == ISSUER + "/token":
            self.refreshes += 1
            if self.failure:
                response.ok, response.status_code = False, self.failure[0]
                response.json.return_value = {"error": self.failure[1]}
                return response
            user = kwargs["data"]["refresh_token"]
            response.json.return_value = {
                "access_token": self.issue_token(user)[0],
                "refresh_token": user,
                "expires_in": self.token_lifetime,
            }
            return response
        self.authenticate("upload", kwargs["headers"])
        self.sleep(40)  # every upload takes a while
        response.json.return_value = {"message": "uploaded"}
        return response

    def operation(self, name, answer):
        """Return an API operation that checks its token."""

        def call(_request_options, **_kwargs):
            self.authenticate(name, _request_options["headers"])
            return Mock(result=lambda: (answer(), Mock(status_code=200)))

        return call

    def status(self):
        """Return the next workflow status, staying at the last one."""
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return {"status": status, "name": "analysis.1"}

    def api_client(self):
        """Return the generated API client double."""
        client = Mock()
        client.swagger_spec.spec_dict = {"paths": {}}
        client.api.upload_file.operation.path_name = "/api/upload"
        answers = {
            "get_you": lambda: {"email": "jane@example.org"},
            "start_workflow": lambda: {"status": "running"},
            "get_workflow_status": self.status,
            "get_workflow_logs": lambda: {
                "live_logs_enabled": True,
                "logs": {"workflow_logs": "line", "job_logs": []},
            },
            "get_files": lambda: {"items": []},
        }
        for name, answer in answers.items():
            setattr(client.api, name, self.operation(name, answer))
        return client


@pytest.fixture()
def backend(monkeypatch):
    """Return a function that starts the fake backend and logs in."""

    def start(token_lifetime=300):
        fake = FakeBackend(token_lifetime)
        monkeypatch.setattr(oidc, "utcnow", fake.client_now)
        for module in ("workflow", "utils"):
            monkeypatch.setattr(
                f"reana_client.cli.{module}.time", Mock(sleep=fake.sleep)
            )
        monkeypatch.setattr("requests.post", fake.post)
        monkeypatch.setattr(api, "current_rs_api_client", fake.api_client())
        fake.login()
        return fake

    return start


@pytest.fixture()
def upload(tmp_path, monkeypatch):
    """Return a function that uploads 20 files, each taking 40 seconds."""

    def run():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        monkeypatch.chdir(workspace)
        for number in range(20):
            (workspace / f"{number}.txt").write_text("data")
        return CliRunner().invoke(cli, ["upload", "-w", "analysis.1", str(workspace)])

    return run


class _EndlessPolling(BaseException):
    """Raised when the CWL runner keeps polling long after the workflow ended.

    It derives from ``BaseException``, so that the error handling of the
    runner cannot hide it.
    """


@pytest.fixture()
def run_cwl(tmp_path, monkeypatch):
    """Return a function that runs a CWL workflow lasting 1000 seconds."""

    def run(fake):
        module = "reana_client.cli.cwl_runner."
        monkeypatch.setattr(module + "_import_cwltool", Mock())
        monkeypatch.setattr(module + "get_file_dependencies_obj", Mock())
        monkeypatch.setattr(module + "findfiles", Mock(return_value=[]))
        monkeypatch.setattr(module + "upload_files", Mock())
        monkeypatch.setattr(
            module + "_create_cwl_workflow",
            Mock(return_value=({"workflow_name": "cwl", "workflow_id": "1"}, {})),
        )
        monkeypatch.setattr(module + "sleep", fake.sleep)
        # The workflow runs until the engine reports its final output.
        fake.statuses = ["running"]

        def logs():
            if fake.elapsed > 2000:
                raise _EndlessPolling()
            if fake.elapsed < 1000:
                return {"logs": {"workflow_logs": "..."}}
            return {
                "logs": {
                    "workflow_logs": (
                        "FinalOutput{}FinalOutput\n"
                        "INFO Final process status is success\n"
                    )
                }
            }

        api.current_rs_api_client.api.get_workflow_logs = fake.operation("logs", logs)
        workflow = tmp_path / "workflow.cwl"
        workflow.write_text("class: Workflow\n")
        return CliRunner().invoke(cwl_runner, ["--quiet", str(workflow)])

    return run


FOLLOW = ["start", "-w", "analysis.1", "--follow"]


@pytest.mark.parametrize(
    "arguments",
    [
        FOLLOW,
        ["logs", "-w", "analysis.1", "--follow", "-i", "10"],
    ],
    ids=["start", "logs"],
)
def test_follow_outlives_access_token(backend, arguments):
    """Following a long workflow refreshes the token whenever it is needed."""
    fake = backend()
    result = CliRunner().invoke(cli, arguments)
    assert result.exit_code == 0, result.output
    assert fake.elapsed >= 1000
    assert fake.refreshes == fake.elapsed // 240


def test_upload_outlives_access_token(backend, upload):
    """All files are uploaded, even if the token expires between two of them."""
    fake = backend()
    result = upload()
    assert result.exit_code == 0, result.output
    assert result.output.count("was successfully uploaded") == 20
    assert fake.refreshes == 3


def test_cwl_runner_outlives_access_token(backend, run_cwl):
    """The CWL runner polls the logs with a fresh token as well."""
    fake = backend()
    result = run_cwl(fake)
    assert result.exit_code == 0, result.output
    assert fake.refreshes == 4


@pytest.mark.parametrize("clock_error", [-3600, -25, 0, 25, 3600])
@pytest.mark.parametrize("lifetime", [20, 45])
def test_short_lived_tokens_are_refreshed_in_time(backend, lifetime, clock_error):
    """Tokens living for less than the leeway are refreshed at half their life.

    This holds even if the clocks of the client and of the issuer differ.
    """
    fake = backend(token_lifetime=lifetime)
    fake.client_clock_error = clock_error
    fake.login()
    result = CliRunner().invoke(cli, FOLLOW)
    assert result.exit_code == 0, result.output
    assert fake.refreshes <= 1 + fake.elapsed / (lifetime / 2)


def test_short_lived_tokens_without_issue_time(backend):
    """The optional issue time is not needed to refresh such tokens in time."""
    fake = backend(token_lifetime=20)
    fake.tells_issue_time = False
    fake.login()
    result = CliRunner().invoke(cli, FOLLOW)
    assert result.exit_code == 0, result.output
    assert fake.refreshes <= 1 + fake.elapsed / 10


def test_short_lived_token_is_not_refreshed_for_every_request(backend):
    """A quick command refreshes such a token only once."""
    fake = backend(token_lifetime=45)
    fake.statuses = ["running", "running", "finished"]
    result = CliRunner().invoke(cli, FOLLOW)
    assert result.exit_code == 0, result.output
    assert len(fake.requests) > 3
    assert fake.refreshes == 1


@pytest.mark.parametrize("seconds", [20, 60, 3600])
def test_clock_set_back_during_command(backend, seconds):
    """The token is refreshed in time even if the clock is set back meanwhile."""
    fake = backend()

    def status():
        if fake.elapsed == 25:
            fake.client_clock_error = -seconds
        return {"status": "finished" if fake.elapsed > 1000 else "running"}

    operation = fake.operation("get_workflow_status", status)
    api.current_rs_api_client.api.get_workflow_status = operation
    result = CliRunner().invoke(cli, FOLLOW)
    assert result.exit_code == 0, result.output
    assert fake.refreshes <= 5


def test_token_without_lifetime_is_checked_regularly(backend):
    """A token that does not tell its lifetime is checked every 30 seconds."""
    fake = backend()
    saved_token = fake.login()
    token = make_jwt(iss=ISSUER, sub="jane")
    with connection_scope():
        remember_login(token, on_error=Mock())
        fake.sleep(29)
        assert current_access_token(token) == token
        fake.sleep(1)
        assert current_access_token(token) == saved_token


@pytest.mark.parametrize("source", ["option", "environment"])
def test_explicit_token_is_never_replaced(backend, monkeypatch, source):
    """An explicit token is used as it is, even when there is a saved login."""
    fake = backend()
    explicit_token, _ = fake.issue_token("robot")
    arguments = FOLLOW
    if source == "option":
        arguments = FOLLOW + ["-t", explicit_token]
    else:
        monkeypatch.setenv("REANA_ACCESS_TOKEN", explicit_token)
    result = CliRunner().invoke(cli, arguments)
    assert result.exit_code == 1
    assert "Invalid access token." in result.output
    assert {token for _, token in fake.requests} == {explicit_token}
    assert fake.refreshes == 0


def test_python_api_uses_given_token(backend):
    """The Python API never replaces a token, even that of the saved login."""
    fake = backend()
    token = fake.login()
    fake.sleep(280)
    api.get_workflow_status("analysis.1", token)
    assert fake.requests == [("get_workflow_status", token)]
    assert fake.refreshes == 0


def test_refresh_keeps_server_of_running_command(backend):
    """Selecting another server meanwhile does not affect a running command."""
    fake = backend()
    other = "https://other.example.org"
    upsert_server_entry(other, {"access_token": "other-token"}, make_active=False)

    def status():
        if fake.elapsed == 100:
            upsert_server_entry(other, {}, make_active=True)
        return {"status": "finished" if fake.elapsed > 600 else "running"}

    operation = fake.operation("get_workflow_status", status)
    api.current_rs_api_client.api.get_workflow_status = operation
    result = CliRunner().invoke(cli, FOLLOW)
    assert result.exit_code == 0, result.output
    assert fake.refreshes == 2
    assert "other-token" not in {token for _, token in fake.requests}


@pytest.mark.parametrize("new_user", ["jane", "john"])
def test_login_during_upload(backend, upload, new_user):
    """Only the same user may take over a running command by a new login."""
    fake = backend()
    post = fake.post

    def login_after_third_file(url, **kwargs):
        response = post(url, **kwargs)
        if len(fake.requests) == 3 and url != ISSUER + "/token":
            fake.login(new_user)
        return response

    with patch("requests.post", login_after_third_file):
        result = upload()
    assert fake.users() == {"jane"}
    if new_user == "jane":
        assert result.exit_code == 0, result.output
        assert len(fake.requests) == 20
    else:
        assert result.exit_code == 1
        assert result.output.count("changed to another account") == 1
        assert len(fake.requests) == 3


@pytest.mark.parametrize("command", ["start", "upload", "cwl-runner"])
@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ((400, "invalid_grant"), f"Run `reana-client login --server {SERVER}`"),
        ((503, "try again later"), "try again later"),
    ],
    ids=["ended-session", "unavailable-provider"],
)
def test_failed_refresh_stops_command(
    backend, upload, run_cwl, command, failure, message
):
    """A login that cannot be refreshed is reported once and not tried again."""
    fake = backend()
    fake.failure = failure
    if command == "start":
        result = CliRunner().invoke(cli, FOLLOW)
    elif command == "upload":
        result = upload()
    else:
        result = run_cwl(fake)
    assert result.exit_code == 1
    assert result.output.count(message) == 1
    assert "Cannot start workflow" not in result.output
    assert "Traceback" not in result.output
    assert fake.refreshes == 1
    assert fake.elapsed == 240
