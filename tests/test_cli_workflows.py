# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client workflow tests."""

import copy
import json
from typing import List

import pytest
import yaml
from click.testing import CliRunner
from mock import Mock, patch
from reana_commons.testing import make_mock_api_client
from reana_client.api import client as api_client
from reana_client.cli import cli
from reana_client.config import ERROR_MESSAGES, RUN_STATUSES
from reana_client.utils import get_workflow_status_change_msg
from reana_client.version import __version__
from reana_commons.api_client import BaseAPIClient
from reana_commons.config import INTERACTIVE_SESSION_TYPES
from reana_commons.errors import REANAValidationError


def test_workflows_server_not_connected(tmp_path, monkeypatch):
    """Test workflows command when server is not connected."""
    monkeypatch.setenv(
        "REANA_CLIENT_CONFIG", str(tmp_path / "missing-client-config.json")
    )
    monkeypatch.delenv("REANA_SERVER_URL", raising=False)
    runner = CliRunner()
    reana_token = "000000"
    result = runner.invoke(cli, ["list", "-t", reana_token])
    message = "No REANA server is configured."
    assert message in result.output
    assert result.exit_code == 1


def test_workflows_no_token(monkeypatch, client_config):
    """Test workflows command when token is not set."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    monkeypatch.setattr(
        "reana_client.cli.utils.get_access_token",
        lambda: (_ for _ in ()).throw(
            Exception(ERROR_MESSAGES["missing_access_token"])
        ),
    )
    result = runner.invoke(cli, ["list"])
    assert result.exit_code == 1
    assert ERROR_MESSAGES["missing_access_token"] in result.output


@pytest.mark.parametrize(
    "replacement_content",
    [
        "workflow:\n  type: serial\n  specification:\n    steps: []\n",
        "",
        "{}\n",
        "inputs:\n  parameters:\n    when: 2026-07-20\n    flag: yes\n    1: value\n",
    ],
)
def test_restart_posts_noncanonical_spec_atomically(
    tmp_path, replacement_content, client_config
):
    """Restart sends the exact replacement through the atomic operation."""
    replacement = tmp_path / "myreana.yaml"
    replacement.write_text(replacement_content)
    runner = CliRunner(env=client_config("localhost"))
    start_response = {
        "workflow_name": "test",
        "run_number": "1.1",
        "validation_warnings": [{"message": "using latest tag"}],
    }

    with patch(
        "reana_client.api.client.restart_workflow", return_value=start_response
    ) as restart_workflow_mock, patch(
        "reana_client.api.client.get_workflow_status",
        return_value={"status": "running"},
    ):
        result = runner.invoke(
            cli,
            [
                "restart",
                "-t",
                "000000",
                "-w",
                "test.1",
                "-f",
                str(replacement),
            ],
        )

    assert result.exit_code == 0
    assert "using latest tag" in result.output
    restart_workflow_mock.assert_called_once_with(
        "test.1",
        str(replacement),
        "000000",
        {"input_parameters": {}, "operational_options": {}},
    )


@pytest.mark.parametrize("replacement_specification", [False, True])
def test_restart_sends_overrides_for_workspace_validation(
    tmp_path, client_config, replacement_specification
):
    """Overrides absent from stored/local parameters reach server validation."""
    replacement = tmp_path / "replacement.yaml"
    replacement.write_text(
        "workflow: {type: cwl, file: workflow.cwl, parameters: {file: params.yaml}}\n"
    )
    runner = CliRunner(env=client_config("localhost"))

    with patch(
        "reana_client.api.client.get_workflow_parameters"
    ) as stored_parameters, patch(
        "reana_client.api.client.restart_workflow",
        return_value={"workflow_name": "test", "run_number": "1.1"},
    ) as restart_workflow_mock, patch(
        "reana_client.api.client.start_workflow",
        return_value={"workflow_name": "test", "run_number": "1.1"},
    ) as start_workflow_mock, patch(
        "reana_client.api.client.get_workflow_status", return_value={"status": "queued"}
    ):
        result = runner.invoke(
            cli,
            [
                "restart",
                "-t",
                "000000",
                "-w",
                "test.1",
                "-p",
                "value=2",
                "-o",
                "TARGET=result",
            ]
            + (["-f", str(replacement)] if replacement_specification else []),
        )

    assert result.exit_code == 0
    stored_parameters.assert_not_called()
    parameters = {
        "input_parameters": {"value": "2"},
        "operational_options": {"TARGET": "result"},
    }
    if replacement_specification:
        restart_workflow_mock.assert_called_once_with(
            "test.1", str(replacement), "000000", parameters
        )
        start_workflow_mock.assert_not_called()
    else:
        start_workflow_mock.assert_called_once_with(
            "test.1", "000000", dict(parameters, restart=True)
        )
        restart_workflow_mock.assert_not_called()


def test_restart_api_uses_generated_multipart_operation(
    tmp_path, arm_bundle_capability
):
    """The Python client delegates replacement restart transport to Bravado."""
    from reana_client.api.client import restart_workflow

    replacement = tmp_path / "replacement.yaml"
    replacement.write_bytes(b"workflow: {type: serial}\n")
    response = {"status": "queued"}
    http_response = Mock(status_code=200)
    captured = {}

    def generated_operation(**kwargs):
        captured.update(kwargs)
        captured["contents"] = kwargs["replacement"][1].read()
        return Mock(result=Mock(return_value=(response, http_response)))

    mock_api_client = arm_bundle_capability(Mock())
    mock_api_client.api.restart_workflow.side_effect = generated_operation
    with patch("reana_client.api.client.current_rs_api_client", mock_api_client):
        result = restart_workflow(
            "workflow.1",
            str(replacement),
            "token",
            {"input_parameters": {}, "operational_options": {}},
        )

    assert result == response
    assert captured["workflow_id_or_name"] == "workflow.1"
    assert captured["_request_options"]["headers"] == {
        "Authorization": "Bearer token",
        "User-Agent": f"reana-client/{__version__}",
    }
    assert captured["contents"] == replacement.read_bytes()
    assert json.loads(captured["parameters"]) == {
        "input_parameters": {},
        "operational_options": {},
    }


def test_restart_api_rejects_specification_that_grows_while_streaming(
    monkeypatch, tmp_path, arm_bundle_capability
):
    """Replacement streaming aborts if the securely opened file grows."""
    from reana_client.api import client as client_module
    from reana_client.api.client import restart_workflow
    from reana_client.errors import FileUploadError

    replacement = tmp_path / "replacement.yaml"
    replacement.write_bytes(b"1234")
    monkeypatch.setattr(client_module, "SPECIFICATION_BUNDLE_MAX_BYTES", 8)

    def generated_operation(**kwargs):
        with replacement.open("ab") as stream:
            stream.write(b"56789")
        replacement_reader = kwargs["replacement"][1]
        try:
            replacement_reader.read()
        except FileUploadError:
            pass
        # The failure is sticky: a transport retry must not expose the remainder.
        replacement_reader.read()

    mock_api_client = arm_bundle_capability(Mock())
    mock_api_client.api.restart_workflow.side_effect = generated_operation
    with patch("reana_client.api.client.current_rs_api_client", mock_api_client):
        with pytest.raises(FileUploadError, match="too large"):
            restart_workflow("workflow.1", str(replacement), "token", {})


def test_workflows_server_ok(client_config):
    """Test workflows command when server is reachable."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "progress": {
                    "run_started_at": "2018-06-13T09:47:40",
                    "run_finished_at": "2018-06-13T10:30:03",
                },
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = {**client_config("localhost"), "REANA_WORKON": "mytest.1"}
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli, ["list", "-t", reana_token, "--include-progress"]
            )
            message = "RUN_NUMBER"
            assert result.exit_code == 0
            assert message in result.output
            assert "1 *" in result.output


@pytest.mark.parametrize(
    "cli_options,expected_status_filter",
    [
        ([], [status for status in RUN_STATUSES if status != "deleted"]),
        (["--show-deleted-runs"], RUN_STATUSES),
        (["--all"], RUN_STATUSES),
        (["--filter", "status=deleted"], ["deleted"]),
        (["--filter", "status=finished", "--show-deleted-runs"], ["finished"]),
        (["--filter", "status=finished", "--all"], ["finished"]),
        (
            ["--filter", "name=myworkflow"],
            [status for status in RUN_STATUSES if status != "deleted"],
        ),
        (["--filter", "name=myworkflow", "--show-deleted-runs"], RUN_STATUSES),
        (["--filter", "name=myworkflow", "--all"], RUN_STATUSES),
    ],
)
def test_deleted_workflows(
    cli_options: List[str], expected_status_filter: List[str], client_config
):
    """Test whatever deleted workflows are displayed correctly depending on options and filters."""
    # we do not care what response is in this case
    response = {"items": []}
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch("reana_client.api.client.get_workflows") as mock_get_workflows:
            mock_get_workflows.return_value = response
            runner.invoke(cli, ["list", "-t", reana_token] + cli_options)
            kwargs = mock_get_workflows.call_args.kwargs
            assert kwargs["status"] == expected_status_filter


@pytest.mark.parametrize(
    "cli_options, expected_output",
    [
        (
            ["list", "-t", "000000", "--sort", "Run_NUMber"],
            (
                "mytest   15           2018-06-13T10:55:37   -                     -                     running\n"
                "mytest   2            2018-06-13T09:55:35   -                     -                     running\n"
                "mytest   1 *          2018-06-13T09:47:35   2018-06-13T09:47:40   2018-06-13T10:30:03   running"
            ),
        ),
        (
            [
                "list",
                "-t",
                "000000",
                "--include-workspace-size",
                "-h",
                "--sort",
                "size",
            ],
            (
                "mytest   1 *          2018-06-13T09:47:35   2018-06-13T09:47:40   2018-06-13T10:30:03   running   1.55 MiB\n"
                "mytest   2            2018-06-13T09:55:35   -                     -                     running   540 KiB \n"
                "mytest   15           2018-06-13T10:55:37   -                     -                     running   192 KiB "
            ),
        ),
    ],
)
def test_workflows_sorting(cli_options: List[str], expected_output: str, client_config):
    """Test workflows sorting."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "progress": {
                    "run_started_at": "2018-06-13T09:47:40",
                    "run_finished_at": "2018-06-13T10:30:03",
                },
                "size": {"raw": 1622016, "human_readable": "1.55 MiB"},
            },
            {
                "status": "running",
                "created": "2018-06-13T09:55:35",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.2",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a2",
                "size": {"raw": 552960, "human_readable": "540 KiB"},
            },
            {
                "status": "running",
                "created": "2018-06-13T10:55:37",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.15",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a3",
                "size": {"raw": 196608, "human_readable": "192 KiB"},
            },
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = {**client_config("localhost"), "REANA_WORKON": "mytest.1"}
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(cli, cli_options)
            assert result.exit_code == 0
            assert expected_output in result.output


def test_workflows_sessions(client_config):
    """Test list command for getting interactive sessions."""
    response = {
        "items": [
            {
                "created": "2019-03-19T14:37:58",
                "id": "29136cd0-b259-4d48-8c1e-afe3572df408",
                "name": "workflow.1",
                "session_type": "jupyter",
                "session_uri": "/29136cd0-b259-4d48-8c1e-afe3572df408",
                "session_secret": "notebook-secret",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "status": "created",
                "user": "00000000-0000-0000-0000-000000000000",
                "session_status": "created",
            },
            {
                "created": "2019-03-19T14:38:58",
                "id": "39136cd0-b259-4d48-8c1e-afe3572df409",
                "name": "workflow.2",
                "session_type": "jupyter",
                "session_uri": "/39136cd0-b259-4d48-8c1e-afe3572df409",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "status": "created",
                "user": "00000000-0000-0000-0000-000000000000",
                "session_status": "created",
            },
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = {**client_config("localhost"), "REANA_WORKON": "mytest.1"}
    reana_token = "000000"
    runner = CliRunner(env=env)
    mock_api_client = make_mock_api_client("reana-server")(
        mock_response, mock_http_response
    )
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            mock_api_client,
        ), patch(
            "reana_client.api.client.get_workflows",
            wraps=api_client.get_workflows,
        ) as get_workflows_mock:
            result = runner.invoke(cli, ["list", "-t", reana_token, "--sessions"])
            message = "RUN_NUMBER"
            assert result.exit_code == 0
            assert message in result.output
            assert "?token=notebook-secret" in result.output
            assert (
                "https://localhost/39136cd0-b259-4d48-8c1e-afe3572df409"
                in result.output
            )
            assert get_workflows_mock.call_count == 1
            assert (
                get_workflows_mock.call_args.kwargs["include_session_secrets"] is True
            )


def test_workflows_valid_json(monkeypatch, client_config):
    """Test workflows command with --json and -v flags."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "progress": {},
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(cli, ["list", "-v", "-t", reana_token, "--json"])
            assert result.exit_code == 0


@pytest.mark.parametrize("run_number", ["3", "3.1"])
@pytest.mark.parametrize("options", [[], ["--format", "run_number"]])
def test_workflows_json_run_number_has_no_selection_marker(
    client_config, run_number, options
):
    """Test that selecting a workflow does not decorate its JSON run number."""
    workflow_name = "mytest." + run_number
    response = [
        {
            "name": workflow_name,
            "status": "running",
            "created": "2026-12-23T00:00:00Z",
            "progress": {},
        }
    ]
    env = {**client_config("localhost"), "REANA_WORKON": workflow_name}
    runner = CliRunner(env=env)
    with patch("reana_client.api.client.get_workflows", return_value=response):
        result = runner.invoke(cli, ["list", "-t", "000000", "--json", *options])

    assert result.exit_code == 0, result.output
    workflows = json.loads(result.output)
    assert len(workflows) == 1
    assert workflows[0]["run_number"] == run_number


@pytest.mark.parametrize(
    "options", [[], ["--format", "started,ended,id,user,duration,size"]]
)
def test_workflows_json_missing_values_are_null(client_config, options):
    """Test that missing workflow metadata stays null in JSON output."""
    response = [
        {
            "name": "mytest.1",
            "created": "2026-12-23T00:00:00",
            "status": "created",
            "progress": {},
        }
    ]
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflows", return_value=response):
        result = runner.invoke(cli, ["list", "-t", "000000", "--json", "-v", *options])

    assert result.exit_code == 0, result.output
    workflow = json.loads(result.output)[0]
    for field in ["started", "ended", "id", "user", "duration", "size"]:
        assert workflow[field] is None, (field, workflow[field])


@pytest.mark.parametrize(
    "size, expected", [(None, None), (-1, None), (0, 0), (2590, 2590)]
)
@pytest.mark.parametrize("options", [[], ["--human-readable"], ["--format", "size"]])
def test_workflows_json_workspace_size_preserves_missing_and_zero(
    client_config, size, expected, options
):
    """Test that JSON workspace sizes stay in bytes or null regardless of flags."""
    response = [
        {
            "name": "mytest.1",
            "created": "2026-12-23T00:00:00",
            "status": "created",
            "progress": {},
            "size": {"raw": size, "human_readable": "unused in JSON"},
        }
    ]
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflows", return_value=response):
        result = runner.invoke(
            cli,
            ["list", "-t", "000000", "--json", "--include-workspace-size", *options],
        )

    assert result.exit_code == 0, result.output
    actual = json.loads(result.output)[0]["size"]
    assert actual == expected
    assert type(actual) is type(expected)


@pytest.mark.parametrize(
    "options", [[], ["--human-readable"], ["--format", "name,size"]]
)
def test_workflows_json_sorts_unknown_workspace_sizes_last(client_config, options):
    """Test mixed known and unknown sizes sort without losing zero-byte sizes."""
    size_cases = [
        ("sentinel", {"raw": -1, "human_readable": ""}),
        ("small", {"raw": 5, "human_readable": "5 Bytes"}),
        ("null", {"raw": None, "human_readable": ""}),
        ("empty", {"raw": 0, "human_readable": "0 Bytes"}),
        ("absent", None),
        ("large", {"raw": 2590, "human_readable": "2.59 KB"}),
        ("missing", None),
        ("no_raw", {}),
    ]
    response = []
    for name, size in size_cases:
        workflow = {
            "name": name + ".1",
            "created": "2026-12-23T00:00:00",
            "status": "created",
            "progress": {},
        }
        if name != "missing":
            workflow["size"] = size
        response.append(workflow)
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflows", return_value=response):
        result = runner.invoke(
            cli,
            [
                "list",
                "-t",
                "000000",
                "--json",
                "--include-workspace-size",
                "--sort",
                "size",
                *options,
            ],
        )

    assert result.exit_code == 0, result.output
    workflows = json.loads(result.output)
    assert [workflow["name"] for workflow in workflows] == [
        "large",
        "small",
        "empty",
        "sentinel",
        "null",
        "absent",
        "missing",
        "no_raw",
    ]
    assert [workflow["size"] for workflow in workflows] == [
        2590,
        5,
        0,
        None,
        None,
        None,
        None,
        None,
    ]
    assert type(workflows[2]["size"]) is int


@pytest.mark.parametrize("options", [[], ["--human-readable"]])
def test_workflows_table_shows_unknown_sizes_as_dash(client_config, options):
    """Test that unknown sizes show as a dash, and zero sizes as zero."""
    response = [
        {
            "name": name + ".1",
            "created": "2026-12-23T00:00:00",
            "status": "created",
            "progress": {},
            "size": size,
        }
        for name, size in [
            ("null", {"raw": None, "human_readable": None}),
            ("sentinel", {"raw": -1, "human_readable": ""}),
            ("empty", {"raw": 0, "human_readable": "0 Bytes"}),
            ("large", {"raw": 2590, "human_readable": "2.53 KiB"}),
            ("raw_only", {"raw": 7, "human_readable": None}),
        ]
    ]
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflows", return_value=response):
        result = runner.invoke(
            cli,
            [
                "list",
                "-t",
                "000000",
                "--include-workspace-size",
                "--format",
                "size",
                "--sort",
                "size",
                *options,
            ],
        )

    assert result.exit_code == 0, result.output
    human_readable = bool(options)
    assert [line.strip() for line in result.output.splitlines() if line.strip()] == [
        "SIZE",
        "2.53 KiB" if human_readable else "2590",
        "-" if human_readable else "7",
        "0 Bytes" if human_readable else "0",
        "-",
        "-",
    ]


def test_workflows_json_preserves_zero_duration(client_config):
    """Test that a workflow finishing immediately has a numeric zero duration."""
    response = [
        {
            "name": "mytest.1",
            "created": "2026-12-23T00:00:00",
            "status": "finished",
            "progress": {
                "run_started_at": "2026-12-23T00:00:00",
                "run_finished_at": "2026-12-23T00:00:00",
            },
        }
    ]
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflows", return_value=response):
        result = runner.invoke(
            cli, ["list", "-t", "000000", "--json", "--include-duration"]
        )

    assert result.exit_code == 0, result.output
    duration = json.loads(result.output)[0]["duration"]
    assert type(duration) is int
    assert duration == 0


def test_workflows_include_progress(client_config):
    """Test workflows command with --include-progress flag."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "progress": {
                    "total": {"job_ids": [], "total": 5},
                    "running": {"job_ids": [], "total": 3},
                    "finished": {"job_ids": [], "total": 2},
                    "failed": {"job_ids": [], "total": 0},
                },
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli, ["list", "--include-progress", "-t", reana_token]
            )
            assert result.exit_code == 0
            assert "PROGRESS" in result.output
            assert "2/5" in result.output


def test_workflows_without_include_progress(client_config):
    """Test workflows command without --include-progress flag."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "progress": {
                    "run_started_at": "2021-05-10T12:55:04",
                    "run_finished_at": "2021-05-10T12:55:23",
                },
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(cli, ["list", "-t", reana_token])
            assert result.exit_code == 0
            assert "PROGRESS" not in result.output
            assert "STARTED" in result.output
            assert "2021-05-10T12:55:04" in result.output


def test_workflows_include_workspace_size(client_config):
    """Test workflows command with --include-workspace-size flag."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"human_readable": "15.97 MiB", "raw": 16741346},
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli, ["list", "--include-workspace-size", "-t", reana_token]
            )
            assert result.exit_code == 0
            assert "SIZE" in result.output
            assert "16741346" in result.output


def test_workflows_without_include_workspace_size(client_config):
    """Test workflows command without --include-workspace-size flag."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"human_readable": "", "raw": -1},
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(cli, ["list", "-t", reana_token])
            assert result.exit_code == 0
            assert "SIZE" not in result.output


def test_workflows_format(client_config):
    """Test workflows command with --format."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
            },
            {
                "status": "failed",
                "created": "2018-06-14T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.2",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a2",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
            },
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    _format = "status=failed"
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                ["list", "-t", reana_token, "--json", '--format="{}"'.format(_format)],
            )
            json_response = json.loads(result.output)
            assert result.exit_code == 0
            assert isinstance(json_response, list)
            assert len(json_response) == 1
            assert "status" in json_response[0]
            assert json_response[0]["status"] == "failed"


def test_workflows_filter(client_config):
    """Test workflows command with --filter."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 340, "human_readable": "340 Bytes"},
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    filter = "status=running"
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                ["list", "-t", reana_token, "--json", "--filter", filter],
            )
            json_response = json.loads(result.output)
            assert result.exit_code == 0
            assert isinstance(json_response, list)
            assert len(json_response) == 1
            assert "status" in json_response[0]
            assert "running" in json_response[0]["status"]


def test_workflows_shared(client_config):
    """Test workflow list command with --shared flag."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "progress": {},
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(cli, ["list", "--shared", "-t", reana_token])
            assert result.exit_code == 0
            assert "SHARED_WITH" in result.output
            assert "SHARED_BY" in result.output


def test_workflows_shared_with(client_config):
    """Test workflow list command with --shared-with flag."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "progress": {},
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli, ["list", "--shared-with", "anybody", "-t", reana_token]
            )
            assert result.exit_code == 0
            assert "SHARED_WITH" in result.output
            assert "SHARED_BY" not in result.output


@pytest.mark.parametrize(
    "addresses",
    [None, [], ["alice@example.org"], ["alice@example.org", "bob@example.org"]],
)
@pytest.mark.parametrize(
    "options",
    [
        ["--shared"],
        ["--shared-with", "anybody"],
        ["--shared", "--format", "shared_with"],
    ],
)
def test_workflows_json_shared_with_is_a_list(client_config, addresses, options):
    """Test that JSON keeps visible recipients as a list, including an empty one."""
    workflow = {
        "name": "mytest.1",
        "created": "2026-12-23T00:00:00",
        "status": "created",
        "progress": {},
    }
    if addresses is not None:
        workflow["shared_with"] = addresses
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflows", return_value=[workflow]):
        result = runner.invoke(cli, ["list", "-t", "000000", "--json", *options])

    assert result.exit_code == 0, result.output
    workflows = json.loads(result.output)
    assert len(workflows) == 1
    assert isinstance(workflows[0]["shared_with"], list)
    assert workflows[0]["shared_with"] == (addresses if addresses is not None else [])


def test_workflows_json_format_filters_shared_with_list(client_config):
    """A recipient value filter still matches JSON lists and selects columns."""
    workflows = [
        {
            "name": f"{name}.1",
            "created": "2026-12-23T00:00:00",
            "status": "created",
            "progress": {},
            "shared_with": addresses,
        }
        for name, addresses in [
            ("matching", ["jane@example.org"]),
            ("different", ["other@example.org"]),
            ("unshared", []),
        ]
    ]
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflows", return_value=workflows):
        result = runner.invoke(
            cli,
            [
                "list",
                "-t",
                "000000",
                "--shared",
                "--json",
                "--format",
                "name,shared_with=jane@example.org",
            ],
        )

    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == [
        {"name": "matching", "shared_with": ["jane@example.org"]}
    ]


@pytest.mark.parametrize(
    "addresses, expected",
    [
        ([], "-"),
        (
            ["alice@example.org", "bob@example.org"],
            "alice@example.org, bob@example.org",
        ),
    ],
)
def test_workflows_table_shared_with_format(client_config, addresses, expected):
    """Test that terminal recipients remain comma-separated or a placeholder."""
    workflow = {
        "name": "mytest.1",
        "created": "2026-12-23T00:00:00",
        "status": "created",
        "progress": {},
        "shared_with": addresses,
    }
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflows", return_value=[workflow]):
        result = runner.invoke(
            cli, ["list", "-t", "000000", "--shared", "--format", "shared_with"]
        )

    assert result.exit_code == 0, result.output
    lines = [line.strip() for line in result.output.splitlines() if line.strip()]
    assert lines == ["SHARED_WITH", expected]


def test_workflows_shared_by(client_config):
    """Test workflow list command with --shared-by flag."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "progress": {},
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli, ["list", "--shared-by", "anybody", "-t", reana_token]
            )
            assert result.exit_code == 0
            assert "SHARED_WITH" not in result.output
            assert "SHARED_BY" in result.output


def test_workflows_shared_with_and_shared_by(client_config):
    """Test workflow list command with --shared-with and --shared-by flags."""
    response = {
        "items": [
            {
                "status": "running",
                "created": "2018-06-13T09:47:35.66097",
                "user": "00000000-0000-0000-0000-000000000000",
                "name": "mytest.1",
                "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
                "progress": {},
            }
        ]
    }
    status_code = 200
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                [
                    "list",
                    "--shared-with",
                    "anybody",
                    "--shared-by",
                    "anybody",
                    "-t",
                    reana_token,
                ],
            )
            assert result.exit_code == 2
            assert (
                "Please provide either --shared-by or --shared-with, not both"
                in result.output
            )


def test_workflow_create_failed(client_config):
    """Test workflow create when creation fails."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    result = runner.invoke(cli, ["create"])
    message = "Error: No REANA specification file (reana.yaml) found"
    assert message in result.output
    assert result.exit_code == 1


def test_workflow_create_successful(create_yaml_workflow_schema, client_config):
    """Test workflow create when creation is successful.

    The specification bundle is loaded and validated server-side; the client
    uploads the raw bundle and renders the returned workflow name.
    """
    response = {
        "message": "The workflow has been successfully created.",
        "workflow_id": "cdcf48b1-c2f3-4693-8230-b066e088c6ac",
        "workflow_name": "mytest.1",
    }
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolated_filesystem():
        with open("reana.yaml", "w") as f:
            f.write(create_yaml_workflow_schema)
        with patch(
            "reana_client.api.client.create_workflow_from_bundle",
            return_value=response,
        ) as create_mock, patch(
            "reana_client.cli.workflow.upload_files"
        ) as upload_mock:
            result = runner.invoke(cli, ["create", "-t", "000000"])
        assert result.exit_code == 0
        assert response["workflow_name"] in result.output
        create_mock.assert_called_once()
        # The server seeds the spec into the workspace; create must not upload it.
        upload_mock.assert_not_called()


def test_workflow_create_not_valid_name(create_yaml_workflow_schema, client_config):
    """Test workflow create when creation is successfull."""
    env = client_config("localhost")
    illegal_workflow_name = "workflow.name"
    runner = CliRunner(env=env)
    result = runner.invoke(cli, ["create", "-n", illegal_workflow_name])
    message = 'Workflow name {} contains illegal character "{}"'.format(
        illegal_workflow_name, "."
    )
    assert message in result.output
    assert result.exit_code == 1


def test_workflow_create_image_not_authorized(
    create_yaml_workflow_schema, client_config
):
    """Test that create surfaces a server-side image validation error (exit 1).

    Image vetting now happens server-side; the client renders whatever error the
    server returns when creating from the raw bundle.
    """
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolated_filesystem():
        with open("reana.yaml", "w") as f:
            f.write(create_yaml_workflow_schema)
        with patch(
            "reana_client.api.client.create_workflow_from_bundle",
            side_effect=Exception("Image not allowed: malicious:latest"),
        ):
            result = runner.invoke(
                cli, ["create", "-t", reana_token, "--file", "reana.yaml"]
            )
    assert result.exit_code == 1
    assert "Image not allowed" in result.output


@pytest.mark.parametrize(
    "status, exit_code",
    [
        ("created", 0),
        ("pending", 0),
        ("queued", 0),
        ("running", 0),
        ("finished", 0),
        ("failed", 1),
        ("deleted", 1),
        ("stopped", 1),
    ],
)
def test_workflow_start_successful(status, exit_code, client_config):
    """Test workflow start when creation is successfull."""
    workflow_name = "mytest.1"
    response = {
        "status": status,
        "message": "Server message",
        "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
        "workflow_name": workflow_name,
        "user": "00000000-0000-0000-0000-000000000000",
        "validation_warnings": [{"message": "using latest tag"}],
    }
    status_code = 200
    reana_token = "000000"
    expected_message = get_workflow_status_change_msg(workflow_name, status)
    mock_http_response = Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli, ["start", "-t", reana_token, "-w", response["workflow_name"]]
            )
            assert result.exit_code == exit_code
            assert "using latest tag" in result.output
            assert expected_message in result.output


@pytest.mark.parametrize(
    "initial_status, final_status, exit_code",
    [
        ("running", "finished", 0),
        ("running", "failed", 1),
        ("running", "stopped", 1),
        ("queued", "finished", 0),
        ("pending", "deleted", 1),
    ],
)
@patch("reana_client.cli.workflow.TIMECHECK", 0)
def test_workflow_start_follow(initial_status, final_status, exit_code, client_config):
    """Test start workflow with follow flag."""
    workflow_name = "mytest.1"
    initial_reponse = {
        "status": initial_status,
        "message": "Server message",
        "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
        "workflow_name": workflow_name,
        "user": "00000000-0000-0000-0000-000000000000",
        "size": {"raw": 0, "human_readable": "0 Bytes"},
    }
    final_reponse = {
        "status": final_status,
        "message": "Server message",
        "id": "256b25f4-4cfb-4684-b7a8-73872ef455a1",
        "workflow_name": workflow_name,
        "user": "00000000-0000-0000-0000-000000000000",
        "size": {"raw": 340, "human_readable": "340 Bytes"},
    }
    initial_expected_message = get_workflow_status_change_msg(
        workflow_name, initial_status
    )
    final_Expected_message = get_workflow_status_change_msg(workflow_name, final_status)
    status_code = 200
    mock_http_response = Mock()
    mock_http_response.status_code = status_code
    mock_api_client = Mock()
    mock_start_workflow_result = Mock(
        return_value=(mock_http_response, mock_http_response)
    )
    mock_api_client.api.start_workflow.return_value = Mock(
        result=mock_start_workflow_result
    )
    mock_get_workflow_status_result = Mock(
        side_effect=[
            (initial_reponse, mock_http_response),
            (final_reponse, mock_http_response),
        ]
    )
    mock_api_client.api.get_workflow_status.return_value = Mock(
        result=mock_get_workflow_status_result
    )

    # Also need to mock API calls made by get_files
    get_files_response = {"items": []}
    mock_get_files_result = Mock(return_value=(get_files_response, mock_http_response))
    mock_api_client.api.get_files.return_value = Mock(result=mock_get_files_result)
    mock_api_client.swagger_spec.spec_dict = {"paths": {}}

    reana_token = "000000"
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch("reana_client.api.client.current_rs_api_client", mock_api_client):
            result = runner.invoke(
                cli, ["start", "-t", reana_token, "-w", workflow_name, "--follow"]
            )
            assert result.exit_code == exit_code
            assert initial_expected_message in result.output
            assert final_Expected_message in result.output
            if final_status == "finished":
                assert "Listing workflow output files..." in result.output


def test_workflows_validate(create_yaml_workflow_schema, client_config):
    """Test that a valid server-side validation report is rendered as success."""
    env = client_config("localhost")
    reana_token = "000000"
    report = {
        "valid": True,
        "errors": [],
        "warnings": [],
        "reana_specification": {},
    }
    runner = CliRunner(env=env)
    with runner.isolated_filesystem():
        with open("reana.yaml", "w") as f:
            f.write(create_yaml_workflow_schema)
        with patch(
            "reana_client.api.client.validate_workflow_spec_bundle",
            return_value=report,
        ):
            result = runner.invoke(
                cli, ["validate", "-t", reana_token, "--file", "reana.yaml"]
            )
        assert result.exit_code == 0
        assert "Valid REANA specification file." in result.output


def test_workflows_validate_forwards_environment_flags(
    create_yaml_workflow_schema, client_config
):
    """Only --environments is forwarded; --pull remains a local operation."""
    env = client_config("localhost")
    report = {
        "valid": True,
        "errors": [],
        "warnings": [],
        "reana_specification": {},
        "environments_truncated": True,
    }
    runner = CliRunner(env=env)
    with runner.isolated_filesystem():
        with open("reana.yaml", "w") as f:
            f.write(create_yaml_workflow_schema)
        with patch(
            "reana_client.api.client.validate_workflow_spec_bundle",
            return_value=report,
        ) as validate_mock:
            result = runner.invoke(
                cli,
                [
                    "validate",
                    "-t",
                    "000000",
                    "--file",
                    "reana.yaml",
                    "--environments",
                    "--pull",
                ],
            )
        assert result.exit_code == 0
        assert validate_mock.call_args.kwargs.get("environments") is True
        assert "pull" not in validate_mock.call_args.kwargs
        assert "local environment checks were incomplete" in result.output


def test_workflows_validate_uses_per_identity_environment_records(
    create_yaml_workflow_schema, client_config
):
    """The deep image check receives per-step runtime identities from server."""
    env = client_config("localhost")
    environments = [
        {"image": "busybox:1.36", "runtime_uid": 1000, "runtime_gid": 0},
        {"image": "busybox:1.36", "runtime_uid": 2000, "runtime_gid": 0},
    ]
    report = {
        "valid": True,
        "errors": [],
        "warnings": [],
        "reana_specification": {},
        "environments": environments,
    }
    runner = CliRunner(env=env)
    with runner.isolated_filesystem():
        with open("reana.yaml", "w") as f:
            f.write(create_yaml_workflow_schema)
        with patch(
            "reana_client.api.client.validate_workflow_spec_bundle",
            return_value=report,
        ), patch(
            "reana_client.cli.workflow.check_images_locally",
            return_value=[],
        ) as check_mock:
            result = runner.invoke(
                cli,
                [
                    "validate",
                    "-t",
                    "000000",
                    "--file",
                    "reana.yaml",
                    "--environments",
                    "--pull",
                ],
            )

    assert result.exit_code == 0
    assert check_mock.call_args.args[0] == environments


def test_workflows_validate_image_not_authorized(
    create_yaml_workflow_schema, client_config
):
    """Test that an invalid server-side report exits with code 1 and shows errors.

    Image vetting now runs server-side; the client renders the structured report.
    """
    env = client_config("localhost")
    reana_token = "000000"
    report = {
        "valid": False,
        "warnings": [],
        "errors": [
            {
                "message": "Image not allowed: malicious:latest",
                "code": "image_not_allowed",
            }
        ],
    }
    runner = CliRunner(env=env)
    with runner.isolated_filesystem():
        with open("reana.yaml", "w") as f:
            f.write(create_yaml_workflow_schema)
        with patch(
            "reana_client.api.client.validate_workflow_spec_bundle",
            return_value=report,
        ):
            result = runner.invoke(
                cli, ["validate", "-t", reana_token, "--file", "reana.yaml"]
            )
        assert result.exit_code == 1
        assert "Image not allowed" in result.output


def test_get_workflow_status_ok(client_config):
    """Test workflow status."""
    status_code = 200
    response = {
        "created": "2018-10-29T12:50:12",
        "id": "4e576cf9-a946-4346-9cde-7712f8dcbb3f",
        "logs": "",
        "name": "workflow.5",
        "progress": {
            "current_command": None,
            "current_step_name": None,
            "failed": {"job_ids": [], "total": 0},
            "finished": {"job_ids": [], "total": 0},
            "run_started_at": "2018-10-29T12:51:04",
            "running": {"job_ids": [], "total": 0},
            "total": {"job_ids": [], "total": 1},
        },
        "status": "running",
        "user": "00000000-0000-0000-0000-000000000000",
    }
    env = client_config("localhost")
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                ["status", "-t", reana_token, "--json", "-v", "-w", response["name"]],
            )
            json_response = json.loads(result.output)
            assert result.exit_code == 0
            assert isinstance(json_response, list)
            assert len(json_response) == 1
            assert json_response[0]["name"] in response["name"]


@pytest.mark.parametrize(
    "progress, expected",
    [
        pytest.param(
            {"total": {"total": 0}, "finished": {"total": 0}}, "-/-", id="zero-total"
        ),
        pytest.param(
            {"total": {"total": 5}, "finished": {"total": 2}},
            "2/5",
            id="positive-total",
        ),
        pytest.param({"total": {"total": 5}}, "0/5", id="missing-finished"),
        pytest.param({"total": {}}, "-/-", id="empty-total-object"),
        pytest.param({}, None, id="missing-total"),
        pytest.param({"total": None}, None, id="null-total"),
    ],
)
@pytest.mark.parametrize("options", [[], ["--format", "name,progress"]])
def test_workflow_status_json_progress_matches_total_presence(
    client_config, progress, expected, options
):
    """Test that JSON includes progress when a total object exists, as in Go."""
    response = {
        "name": "mytest.1",
        "created": "2026-12-23T00:00:00",
        "status": "created",
        "progress": progress,
    }
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflow_status", return_value=response):
        result = runner.invoke(
            cli, ["status", "-t", "000000", "-w", "mytest.1", "--json", *options]
        )

    assert result.exit_code == 0, result.output
    workflows = json.loads(result.output)
    assert len(workflows) == 1
    if expected is None:
        assert "progress" not in workflows[0]
    else:
        assert workflows[0]["progress"] == expected


@pytest.mark.parametrize("total, expected", [(0, None), (5, "2/5")])
def test_workflow_status_table_keeps_progress_column_rule(
    client_config, total, expected
):
    """Test that terminal status still shows progress only for a nonzero total."""
    response = {
        "name": "mytest.1",
        "created": "2026-12-23T00:00:00",
        "status": "created",
        "progress": {
            "total": {"total": total},
            "finished": {"total": 2 if total else 0},
        },
    }
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflow_status", return_value=response):
        result = runner.invoke(cli, ["status", "-t", "000000", "-w", "mytest.1"])

    assert result.exit_code == 0, result.output
    if expected is None:
        assert "PROGRESS" not in result.output
    else:
        assert "PROGRESS" in result.output
        assert expected in result.output


@pytest.mark.parametrize("duration", [None, 0])
@pytest.mark.parametrize("options", [[], ["--format", "duration"]])
def test_workflow_status_json_duration_preserves_missing_and_zero(
    client_config, duration, options
):
    """Test that JSON duration distinguishes an unstarted run from zero seconds."""
    progress = {"total": {"total": 0}}
    if duration == 0:
        progress.update(
            {
                "run_started_at": "2026-12-23T00:00:00",
                "run_finished_at": "2026-12-23T00:00:00",
            }
        )
    response = {
        "name": "mytest.1",
        "created": "2026-12-23T00:00:00",
        "status": "created" if duration is None else "finished",
        "progress": progress,
    }
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflow_status", return_value=response):
        result = runner.invoke(
            cli,
            [
                "status",
                "-t",
                "000000",
                "-w",
                "mytest.1",
                "--json",
                "--include-duration",
                *options,
            ],
        )

    assert result.exit_code == 0, result.output
    actual = json.loads(result.output)[0]["duration"]
    assert actual == duration
    assert type(actual) is type(duration)


def test_workflow_status_json_missing_created_is_null(client_config):
    """Test that a missing creation time is not converted to the text None."""
    response = {
        "name": "mytest.1",
        "created": None,
        "status": "created",
        "progress": {"total": {"total": 0}},
    }
    runner = CliRunner(env=client_config("localhost"))
    with patch("reana_client.api.client.get_workflow_status", return_value=response):
        result = runner.invoke(
            cli, ["status", "-t", "000000", "-w", "mytest.1", "--json"]
        )

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)[0]["created"] is None


def test_get_workflow_logs(client_config):
    """Test workflow logs."""
    status_code = 200
    response = {
        "logs": {
            "workflow_logs": "workflow logs test",
            "job_logs": [],
            "service_logs": {},
            "engine_specific": None,
        },
        "user": "00000000-0000-0000-0000-000000000000",
        "workflow_id": "26a55924-83c9-493b-841b-8fd7629e25c9",
        "workflow_name": "helloworld-serial-kubernetes0.3",
    }
    env = client_config("localhost")
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                ["logs", "-t", reana_token, "--json", "-w", response["workflow_name"]],
            )
            json_response = json.loads(result.output)
            assert result.exit_code == 0
            assert isinstance(json_response, dict)
            assert json_response["logs"]["workflow_logs"] == "workflow logs test"
            assert json_response["workflow_id"] == response["workflow_id"]


def test_workflow_logs_refuses_json_with_follow(client_config, streams_runner):
    """Test that logs refuses --json together with --follow."""
    env = client_config("localhost")
    runner = streams_runner(env=env)
    with runner.isolation():
        with patch("reana_client.api.client.current_rs_api_client") as api:
            result = runner.invoke(
                cli,
                ["logs", "-t", "000000", "-w", "myanalysis", "--json", "--follow"],
            )
    assert result.exit_code == 2
    assert "--json and --follow cannot be used together" in result.stderr
    assert result.stdout == ""
    api.api.get_workflow_logs.assert_not_called()


@pytest.mark.parametrize(
    "options, option", [(["--page", "1"], "--page"), (["--size", "5"], "--size")]
)
def test_workflow_logs_refuses_follow_with_pagination(
    client_config, streams_runner, options, option
):
    """Test that logs refuses --follow together with --page or --size."""
    env = client_config("localhost")
    runner = streams_runner(env=env)
    with runner.isolation():
        with patch("reana_client.api.client.current_rs_api_client") as api:
            result = runner.invoke(
                cli,
                ["logs", "-t", "000000", "-w", "myanalysis", "--follow", *options],
            )
    assert result.exit_code == 2
    assert f"--follow and {option} cannot be used together" in result.stderr
    api.api.get_workflow_logs.assert_not_called()


def test_workflow_logs_keeps_equals_signs_in_filter_values(
    client_config, streams_runner
):
    """Test that logs passes filter values with equals signs unchanged."""
    env = client_config("localhost")
    runner = streams_runner(env=env)
    with runner.isolation(), patch(
        "reana_client.api.client.get_workflow_logs",
        return_value={
            "workflow_id": "1",
            "logs": {
                "workflow_logs": None,
                "job_logs": [],
                "service_logs": {},
                "engine_specific": None,
            },
        },
    ) as get_workflow_logs:
        result = runner.invoke(
            cli,
            ["logs", "-t", "000000", "-w", "myanalysis", "--json"]
            + ["--filter", "step=year=2024"],
        )
    assert result.exit_code == 0, result.output
    assert get_workflow_logs.call_args.kwargs["steps"] == ["year=2024"]


def test_follow_job_logs_of_the_latest_job(client_config):
    """Test following the latest job of a step, starting afresh when it changes."""

    def reply(jobs):
        return {
            "logs": {
                "workflow_logs": "",
                "job_logs": [
                    {
                        "id": id_,
                        "job_name": "hello1",
                        "status": status,
                        "compute_backend": None,
                        "backend_job_id": None,
                        "docker_img": None,
                        "cmd": None,
                        "logs": logs,
                        "started_at": None,
                        "finished_at": None,
                    }
                    for id_, status, logs in jobs
                ],
                "service_logs": {},
                "engine_specific": None,
            },
            "user": "00000000-0000-0000-0000-000000000000",
            "workflow_id": "26a55924-83c9-493b-841b-8fd7629e25c9",
            "workflow_name": "helloworld",
            "live_logs_enabled": True,
            "page": 1,
            "size": None,
            "total": len(jobs),
            "has_next": False,
            "has_prev": False,
        }

    replies = [
        reply([("first", "running", "attempt\n")]),
        reply([("first", "failed", "attempt\n"), ("second", "running", "attempt\n")]),
        reply(
            [
                ("first", "failed", "attempt\n"),
                ("second", "finished", "attempt\nmore\n"),
            ]
        ),
    ]
    mock_http_response = Mock()
    mock_http_response.status_code = 200
    mock_http_client, mock_result = Mock(), Mock()
    mock_result.result.side_effect = [(r, mock_http_response) for r in replies]
    mock_http_client.request.return_value = mock_result
    runner = CliRunner(env=client_config("localhost"))
    with runner.isolation(), patch(
        "reana_client.api.client.current_rs_api_client",
        BaseAPIClient(
            "reana-server", http_client=mock_http_client, server_url="https://localhost"
        )._client,
    ), patch("reana_client.cli.utils.time.sleep"):
        result = runner.invoke(
            cli,
            ["logs", "-t", "000000", "--follow", "-i", 1, "-w", "helloworld"]
            + ["--filter", "step=hello1"],
        )
    assert result.exit_code == 0, result.output
    assert result.output == (
        "attempt\n"
        "attempt\n"
        "more\n"
        "==> Job has completed, you might want to rerun the command without the "
        "--follow flag.\n"
    )


def test_follow_job_logs(client_config):
    """Test follow job logs."""
    logs = {
        "workflow_logs": "workflow logs test",
        "job_logs": [
            {
                "id": "job_id",
                "job_name": "hello1",
                "compute_backend": "Kubernetes",
                "backend_job_id": "reana-run-job-42532a36-4a41-4acf-a3b0-d61655030f43",
                "docker_img": "docker.io/library/python:3.8-slim",
                "cmd": "python",
                "status": "running",
                "logs": "job test logs\n",
                "started_at": "2024-09-26T09:02:36",
                "finished_at": None,
            }
        ],
    }
    logs_next = copy.deepcopy(logs)
    logs_next["job_logs"][0]["status"] = "stopped"
    logs_next["job_logs"][0]["logs"] = "job test logs\nmore job logs\n"

    response = {
        "logs": logs,
        "user": "00000000-0000-0000-0000-000000000000",
        "workflow_id": "26a55924-83c9-493b-841b-8fd7629e25c9",
        "workflow_name": "helloworld-serial-kubernetes0.3",
        "live_logs_enabled": True,
    }
    response_next = copy.deepcopy(response)
    response_next["logs"] = logs_next

    env = client_config("localhost")
    mock_http_response = Mock()
    mock_http_response.status_code = 200
    reana_token = "000000"
    runner = CliRunner(env=env)

    mock_http_client, mock_result = Mock(), Mock()
    mock_result.result.side_effect = [
        (response, mock_http_response),
        (response_next, mock_http_response),
    ]
    mock_http_client.request.return_value = mock_result

    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            BaseAPIClient(
                "reana-server",
                http_client=mock_http_client,
                server_url="https://localhost",
            )._client,
        ):
            result = runner.invoke(
                cli,
                [
                    "logs",
                    "-t",
                    reana_token,
                    "--follow",
                    "-i",
                    1,
                    "-w",
                    "helloworld-serial-kubernetes0.3",
                    "--filter",
                    "step=hello1",
                ],
            )
            assert result.exit_code == 0
            assert result.output == """job test logs
more job logs
==> Job has completed, you might want to rerun the command without the --follow flag.
"""


def test_follow_live_logs_disabled(client_config, streams_runner):
    """Test follow job logs when live logs are disabled."""
    logs = {
        "workflow_logs": "",
        "job_logs": [
            {
                "id": "job_id",
                "job_name": "hello1",
                "compute_backend": "Kubernetes",
                "backend_job_id": "reana-run-job-42532a36-4a41-4acf-a3b0-d61655030f43",
                "docker_img": "docker.io/library/python:3.8-slim",
                "cmd": "python",
                "status": "running",
                "logs": "",
                "started_at": "2024-09-26T09:02:36",
                "finished_at": None,
            }
        ],
    }

    response = {
        "logs": logs,
        "user": "00000000-0000-0000-0000-000000000000",
        "workflow_id": "26a55924-83c9-493b-841b-8fd7629e25c9",
        "workflow_name": "helloworld-serial-kubernetes0.3",
    }

    env = client_config("localhost")
    mock_http_response = Mock()
    mock_http_response.status_code = 200
    reana_token = "000000"
    runner = streams_runner(env=env)

    mock_http_client, mock_result = Mock(), Mock()
    mock_result.result.side_effect = [
        (response, mock_http_response),
    ]
    mock_http_client.request.return_value = mock_result

    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            BaseAPIClient(
                "reana-server",
                http_client=mock_http_client,
                server_url="https://localhost",
            )._client,
        ):
            result = runner.invoke(
                cli,
                [
                    "logs",
                    "-t",
                    reana_token,
                    "--follow",
                    "-i",
                    1,
                    "-w",
                    "helloworld-serial-kubernetes0.3",
                    "--filter",
                    "step=hello1",
                ],
            )
            assert result.exit_code == 1
            assert result.stdout == ""
            assert result.stderr == (
                "Error: Live logs are not enabled. "
                "Please rerun the command without the --follow flag.\n"
            )


def test_follow_logs_of_a_step_without_job(client_config, streams_runner):
    """Test following the logs of a step that has no job."""
    response = {
        "logs": {"workflow_logs": "", "job_logs": []},
        "live_logs_enabled": True,
        "user": "00000000-0000-0000-0000-000000000000",
        "workflow_id": "26a55924-83c9-493b-841b-8fd7629e25c9",
        "workflow_name": "helloworld-serial-kubernetes0.3",
    }
    mock_http_response = Mock()
    mock_http_response.status_code = 200
    mock_http_client, mock_result = Mock(), Mock()
    mock_result.result.return_value = (response, mock_http_response)
    mock_http_client.request.return_value = mock_result
    runner = streams_runner(env=client_config("localhost"))
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            BaseAPIClient(
                "reana-server",
                http_client=mock_http_client,
                server_url="https://localhost",
            )._client,
        ), patch(
            "reana_client.cli.utils.time.sleep",
            side_effect=AssertionError("kept following"),
        ) as sleep:
            result = runner.invoke(
                cli,
                [
                    "logs",
                    "-t",
                    "000000",
                    "--follow",
                    "-w",
                    "helloworld-serial-kubernetes0.3",
                    "--filter",
                    "step=hello9",
                ],
            )
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == (
        "Error: No job was found for step hello9. Check the step name, "
        "or try again once the step has started.\n"
    )
    assert mock_http_client.request.call_count == 1
    sleep.assert_not_called()


@patch("reana_client.cli.workflow.workflow_create")
@patch("reana_client.cli.workflow.upload_files")
@patch("reana_client.cli.workflow.workflow_start")
def test_run(
    workflow_start_mock,
    upload_file_mock,
    workflow_create_mock,
    create_yaml_workflow_schema,
    client_config,
):
    """Test run command, if wrapped commands are called."""
    reana_workflow_schema = "reana.yaml"
    env = client_config("localhost")
    runner = CliRunner(env=env)
    reana_token = "000000"
    with runner.isolated_filesystem():
        with open(reana_workflow_schema, "w") as f:
            f.write(create_yaml_workflow_schema)
        runner.invoke(
            cli,
            ["run", "-t", reana_token, "-f", reana_workflow_schema],
        )
    assert workflow_create_mock.called is True
    assert upload_file_mock.called is True
    assert workflow_start_mock.called is True


def test_workflow_input_parameters(client_config):
    """Test if not existing input parameters from CLI are applied."""
    status_code = 200
    response = {
        "id": "d9304bdf-0d19-45d9-ae87-d5fd18059193",
        "name": "workflow.19",
        "type": "serial",
        "parameters": {
            "helloworld": "code/helloworld.py",
            "inputfile": "data/names.txt",
            "outputfile": "results/greetings.txt",
            "sleeptime": 2,
        },
    }
    env = client_config("localhost")
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            parameter = "Debug"
            expected_message = "{0}, is not in reana.yaml".format(parameter)
            result = runner.invoke(
                cli,
                [
                    "start",
                    "-t",
                    reana_token,
                    "-w workflow.19",
                    "-p {0}=True".format(parameter),
                ],
            )
            assert expected_message in result.output


@pytest.mark.parametrize(
    "interactive_session_type,reana_info,expected_autoclosure_days",
    [
        (
            session_type,
            {"maximum_interactive_session_inactivity_period": {"value": 30}},
            30,
        )
        for session_type in INTERACTIVE_SESSION_TYPES
    ]
    + [
        (
            INTERACTIVE_SESSION_TYPES[0],
            {"maximum_interactive_session_inactivity_period": {"value": 0}},
            0,
        ),
        (
            INTERACTIVE_SESSION_TYPES[0],
            {"maximum_interactive_session_inactivity_period": {"value": None}},
            None,
        ),
        (
            INTERACTIVE_SESSION_TYPES[0],
            {"maximum_interactive_session_inactivity_period": None},
            None,
        ),
        (INTERACTIVE_SESSION_TYPES[0], dict(), None),
        pytest.param(
            "wrong-interactive-type",
            {"maximum_interactive_session_inactivity_period": {"value": 30}},
            30,
            marks=pytest.mark.xfail,
        ),
    ],
)
def test_open_interactive_session(
    interactive_session_type,
    reana_info,
    expected_autoclosure_days,
    client_config,
    streams_runner,
):
    """Test opening an interactive session."""
    status_code = 200
    workflow_id = "d9304bdf-0d19-45d9-ae87-d5fd18059193"
    response = {"path": "/{}".format(workflow_id)}
    reana_server_url = "https://localhost"
    env = client_config(reana_server_url)
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    reana_token = "000000"
    runner = streams_runner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ), patch(
            "reana_client.api.client.info",
            return_value=reana_info,
        ), patch(
            "reana_client.api.client.get_interactive_session_secret",
            return_value={"session_secret": "notebook-secret"},
        ):
            expected_url_session = "{reana_server_url}/{workflow_id}".format(
                reana_server_url=reana_server_url, workflow_id=workflow_id
            )
            auto_closure_message = "will be automatically closed after"
            result = runner.invoke(
                cli,
                [
                    "open",
                    "-t",
                    reana_token,
                    "-w",
                    workflow_id,
                    interactive_session_type,
                ],
            )
            assert expected_url_session in result.stdout
            assert "?token=notebook-secret" in result.stdout
            assert "It could take several minutes" in result.stderr
            assert "It could take several minutes" not in result.stdout
            if expected_autoclosure_days is None:
                assert auto_closure_message not in result.output
            else:
                assert (
                    f"{auto_closure_message} {expected_autoclosure_days} days"
                    in result.stderr
                )


def test_open_interactive_session_reports_success_when_secret_fetch_fails(
    client_config,
):
    """A transient secret-fetch failure must not be reported as a failed open."""
    status_code = 200
    workflow_id = "d9304bdf-0d19-45d9-ae87-d5fd18059193"
    response = {"path": "/{}".format(workflow_id)}
    reana_server_url = "https://localhost"
    env = client_config(reana_server_url)
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ), patch(
            "reana_client.api.client.info",
            return_value={"maximum_interactive_session_inactivity_period": None},
        ), patch(
            "reana_client.api.client.get_interactive_session_secret",
            side_effect=Exception("temporary error"),
        ):
            result = runner.invoke(
                cli,
                [
                    "open",
                    "-t",
                    reana_token,
                    "-w",
                    workflow_id,
                    INTERACTIVE_SESSION_TYPES[0],
                ],
            )
            assert result.exit_code == 0
            assert "Interactive session opened successfully" in result.output
            assert "?token=" not in result.output
            assert "session was opened, but its access token" in result.output
            assert "Run `reana-client list --sessions`" in result.output
            assert "reana-client open" not in result.output


def test_open_interactive_session_reports_success_when_info_fetch_fails(client_config):
    """Optional policy metadata cannot undo an already-created session."""
    workflow_id = "d9304bdf-0d19-45d9-ae87-d5fd18059193"
    mock_http_response = Mock(status_code=200)
    runner = CliRunner(env=client_config("https://localhost"))
    with runner.isolation(), patch(
        "reana_client.api.client.current_rs_api_client",
        make_mock_api_client("reana-server")(
            {"path": f"/{workflow_id}"}, mock_http_response
        ),
    ), patch(
        "reana_client.api.client.get_interactive_session_secret",
        return_value={"session_secret": "notebook-secret"},
    ), patch(
        "reana_client.api.client.info", side_effect=Exception("temporary error")
    ):
        result = runner.invoke(
            cli,
            [
                "open",
                "-t",
                "000000",
                "-w",
                workflow_id,
                INTERACTIVE_SESSION_TYPES[0],
            ],
        )

    assert result.exit_code == 0
    assert "Interactive session opened successfully" in result.output
    assert "?token=notebook-secret" in result.output
    assert (
        "Could not retrieve the interactive-session inactivity policy" in result.output
    )


def test_close_interactive_session(client_config):
    """Test closing an interactive session."""
    status_code = 200
    workflow = "workflow.1"
    expected_message = (
        "Interactive session for workflow {} "
        "was successfully closed\n".format(workflow)
    )
    reana_server_url = "https://localhost"
    env = client_config(reana_server_url)
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = expected_message
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(cli, ["close", "-t", reana_token, "-w", workflow])
            assert expected_message in result.output


def test_multiple_specifications(create_yaml_workflow_schema, client_config):
    env = client_config("localhost")
    runner = CliRunner(env=env)
    message = "Error: Found 2 REANA specification files " "(reana.yaml, reana.yml)."
    with runner.isolated_filesystem():
        with open("reana.yaml", "w") as reana_schema:
            reana_schema.write(create_yaml_workflow_schema)
        with open("reana.yml", "w") as reana_schema:
            reana_schema.write(create_yaml_workflow_schema)
        result = runner.invoke(cli, ["validate"])
        assert result.exit_code == 1
        assert message in result.output


def test_yml_ext_specification(create_yaml_workflow_schema, client_config):
    env = client_config("localhost")
    runner = CliRunner(env=env)
    reana_token = "000000"
    report = {"valid": True, "errors": [], "warnings": [], "reana_specification": {}}
    # A ``reana.yml`` file is resolved like ``reana.yaml`` and validated server-side.
    with runner.isolated_filesystem():
        with open("reana.yml", "w") as reana_schema:
            reana_schema.write(create_yaml_workflow_schema)
        with patch(
            "reana_client.api.client.validate_workflow_spec_bundle",
            return_value=report,
        ):
            result = runner.invoke(cli, ["validate", "-t", reana_token])
        assert result.exit_code == 0
        assert "Valid REANA specification file." in result.output

    # A bundle without a reana.yaml/reana.yml is rejected client-side.
    message = "Error: No REANA specification file (reana.yaml) found."
    with runner.isolated_filesystem():
        with open("reana.json", "w") as reana_schema:
            reana_schema.write(create_yaml_workflow_schema)
        result = runner.invoke(cli, ["validate", "-t", reana_token])
        assert result.exit_code != 0
        assert message in result.output


def test_run_with_no_inputs(spec_without_inputs, client_config):
    """Test running workflow when specification does not contain inputs."""
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with patch(
        "reana_client.cli.workflow.workflow_create"
    ) as cli_workflow_create, patch(
        "reana_client.cli.workflow.workflow_start"
    ) as cli_workflow_start, patch(
        "reana_client.api.client.get_workflow_specification",
        Mock(return_value={"specification": spec_without_inputs}),
    ) as get_workflow_specification, patch(
        "reana_client.api.client.upload_to_server"
    ) as upload_to_server, runner.isolated_filesystem():
        with open("reana.yaml", "w") as f:
            yaml.dump(spec_without_inputs, f)

        result = runner.invoke(cli, ["run", "-t", reana_token])

        assert result.exit_code == 0
        cli_workflow_create.assert_called()
        cli_workflow_start.assert_called()
        get_workflow_specification.assert_called()
        upload_to_server.assert_not_called()


def test_share_add_workflow(client_config):
    """Test share-add workflows."""
    status_code = 200
    response = {
        "message": "is now read-only shared with",
        "workflow_id": "string",
        "workflow_name": "string",
    }
    env = client_config("localhost")
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-add",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "bob@.cern.ch",
                    "--message",
                    "Test message",
                    "--valid-until",
                    "2024-01-01",
                ],
            )
            assert result.exit_code == 0
            assert response["message"] in result.output


def test_share_remove_workflow(client_config):
    """Test share-remove workflows."""
    status_code = 200
    response = {
        "message": "is no longer shared with",
        "workflow_id": "string",
        "workflow_name": "string",
    }
    env = client_config("localhost")
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-remove",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "bob@.cern.ch",
                ],
            )
            assert result.exit_code == 0
            assert response["message"] in result.output


def test_share_status_workflow(client_config):
    """Test share-status workflows."""
    status_code = 200
    response = {
        "message": "is not shared with anyone",
        "workflow_id": "string",
        "workflow_name": "string",
    }
    env = client_config("localhost")
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-status",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                ],
            )
            assert result.exit_code == 0
            assert response["message"] in result.output


# ---------------------------
# share-add JSON output tests
# ---------------------------


def test_share_add_workflow_json_success(client_config):
    """Test share-add --json outputs valid JSON on success."""
    status_code = 200
    response = {
        "message": "is now read-only shared with",
        "workflow_id": "string",
        "workflow_name": "string",
    }
    env = client_config("localhost")
    mock_http_response = Mock()
    mock_http_response.status_code = status_code
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-add",
                    "--json",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "bob@example.org",
                ],
            )
            assert result.exit_code == 0
            assert result.output == (
                "{\n"
                '  "errors": [],\n'
                '  "shared_with": [\n'
                '    "bob@example.org"\n'
                "  ],\n"
                '  "workflow": "test-workflow.1"\n'
                "}\n"
            )


def test_share_add_workflow_json_all_fail(client_config):
    """Test share-add --json outputs errors and exits 1 when all shares fail."""
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.share_workflow",
            side_effect=Exception("User not found"),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-add",
                    "--json",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "nobody@example.org",
                ],
            )
            assert result.exit_code == 1
            parsed = json.loads(result.output)
            assert parsed["workflow"] == "test-workflow.1"
            assert parsed["shared_with"] == []
            assert len(parsed["errors"]) == 1
            assert "nobody@example.org" in parsed["errors"][0]


def test_share_add_workflow_json_partial_failure(client_config):
    """Test share-add --json reports partial results and exits 1 on any error."""
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.share_workflow",
            side_effect=[None, Exception("User not found")],
        ):
            result = runner.invoke(
                cli,
                [
                    "share-add",
                    "--json",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "bob@example.org",
                    "--user",
                    "nobody@example.org",
                ],
            )
            assert result.exit_code == 1
            parsed = json.loads(result.output)
            assert parsed["shared_with"] == ["bob@example.org"]
            assert len(parsed["errors"]) == 1
            assert "nobody@example.org" in parsed["errors"][0]


# ------------------------------
# share-remove JSON output tests
# ------------------------------


def test_share_remove_workflow_json_success(client_config):
    """Test share-remove --json outputs valid JSON on success."""
    status_code = 200
    response = {
        "message": "is no longer shared with",
        "workflow_id": "string",
        "workflow_name": "string",
    }
    env = client_config("localhost")
    mock_http_response = Mock()
    mock_http_response.status_code = status_code
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-remove",
                    "--json",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "bob@example.org",
                ],
            )
            assert result.exit_code == 0
            assert result.output == (
                "{\n"
                '  "errors": [],\n'
                '  "unshared_with": [\n'
                '    "bob@example.org"\n'
                "  ],\n"
                '  "workflow": "test-workflow.1"\n'
                "}\n"
            )


def test_share_remove_workflow_json_all_fail(client_config):
    """Test share-remove --json outputs errors and exits 1 when all unshares fail."""
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.unshare_workflow",
            side_effect=Exception("Workflow not shared with user"),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-remove",
                    "--json",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "nobody@example.org",
                ],
            )
            assert result.exit_code == 1
            parsed = json.loads(result.output)
            assert parsed["workflow"] == "test-workflow.1"
            assert parsed["unshared_with"] == []
            assert len(parsed["errors"]) == 1
            assert "nobody@example.org" in parsed["errors"][0]


def test_share_remove_workflow_json_partial_failure(client_config):
    """Test share-remove --json reports partial results and exits 1 on any error."""
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.unshare_workflow",
            side_effect=[None, Exception("Workflow not shared with user")],
        ):
            result = runner.invoke(
                cli,
                [
                    "share-remove",
                    "--json",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "bob@example.org",
                    "--user",
                    "nobody@example.org",
                ],
            )
            assert result.exit_code == 1
            parsed = json.loads(result.output)
            assert parsed["unshared_with"] == ["bob@example.org"]
            assert len(parsed["errors"]) == 1
            assert "nobody@example.org" in parsed["errors"][0]


# ------------------------------
# share-status JSON output tests
# ------------------------------


def test_share_status_workflow_json_success(client_config):
    """Test share-status --json outputs a JSON array when workflow is shared."""
    status_code = 200
    response = {
        "shared_with": [
            {"user_email": "bob@example.org", "valid_until": "2025-12-31"},
            {"user_email": "alice@example.org", "valid_until": None},
        ]
    }
    env = client_config("localhost")
    mock_http_response = Mock()
    mock_http_response.status_code = status_code
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-status",
                    "--json",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                ],
            )
            assert result.exit_code == 0
            parsed = json.loads(result.output)
            assert isinstance(parsed, list)
            assert len(parsed) == 2
            by_email = {row["user_email"]: row for row in parsed}
            assert by_email["bob@example.org"]["valid_until"] == "2025-12-31"
            assert by_email["alice@example.org"]["valid_until"] is None


def test_share_status_workflow_json_empty(client_config, streams_runner):
    """Test share-status --json outputs valid JSON when workflow is not shared."""
    status_code = 200
    response = {
        "message": "is not shared with anyone",
        "workflow_id": "string",
        "workflow_name": "string",
    }
    env = client_config("localhost")
    mock_http_response = Mock()
    mock_http_response.status_code = status_code
    reana_token = "000000"
    runner = streams_runner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(response, mock_http_response),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-status",
                    "--json",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                ],
            )
            assert result.exit_code == 0
            parsed = json.loads(result.stdout)
            assert parsed == []


def test_share_status_workflow_error_exits_nonzero(client_config):
    """Test share-status exits 1 when the API call fails."""
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.get_workflow_sharing_status",
            side_effect=Exception("Workflow not found"),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-status",
                    "-t",
                    reana_token,
                    "--workflow",
                    "nonexistent-workflow.1",
                ],
            )
            assert result.exit_code == 1


def test_share_add_workflow_text_error_exits_nonzero(client_config):
    """Test share-add exits 1 (text mode) when the API call fails."""
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.share_workflow",
            side_effect=Exception("User not found"),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-add",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "nobody@example.org",
                ],
            )
            assert result.exit_code == 1
            assert "nobody@example.org" in result.output


def test_share_remove_workflow_text_error_exits_nonzero(client_config):
    """Test share-remove exits 1 (text mode) when the API call fails."""
    env = client_config("localhost")
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.unshare_workflow",
            side_effect=Exception("Workflow not shared with user"),
        ):
            result = runner.invoke(
                cli,
                [
                    "share-remove",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-workflow.1",
                    "--user",
                    "nobody@example.org",
                ],
            )
            assert result.exit_code == 1
            assert "nobody@example.org" in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["create"],
        ["validate"],
        ["run"],
        ["restart", "-w", "myanalysis.1"],
    ],
)
def test_symlinked_specification_is_refused(tmp_path, monkeypatch, args):
    """A symbolic link given as the REANA specification is refused."""
    (tmp_path / "reana-serial.yaml").write_text("version: 0.9.0\n")
    (tmp_path / "reana.yaml").symlink_to("reana-serial.yaml")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(cli, args + ["-f", "reana.yaml"])

    assert result.exit_code == 2
    assert "The selected REANA specification must be a regular file." in (result.output)


def test_symlinked_default_specification_is_refused(tmp_path, monkeypatch):
    """The default reana.yaml is refused when it is a symbolic link."""
    (tmp_path / "reana-serial.yaml").write_text("version: 0.9.0\n")
    (tmp_path / "reana.yaml").symlink_to("reana-serial.yaml")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(cli, ["validate"])

    assert result.exit_code == 2
    assert "The selected REANA specification must be a regular file." in (result.output)


def _run_diff(client_config, response, make_runner=CliRunner):
    """Run ``diff`` against a server replying with ``response``."""
    mock_http_response = Mock(status_code=200)
    runner = make_runner(env=client_config("localhost"))
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(response, mock_http_response),
        ):
            return runner.invoke(cli, ["diff", "wf.1", "wf.2", "-t", "000000"])


def test_workflow_diff_prints_uncoloured_lines_plainly(client_config, monkeypatch):
    """Empty and context lines carry no colour codes on a terminal."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    runner = CliRunner(env=client_config("localhost"))
    with runner.isolation(), patch(
        "reana_client.api.client.current_rs_api_client",
        make_mock_api_client("reana-server")(
            {
                "reana_specification": {"inputs": ["-a", "", " context", "+b"]},
                "workspace_listing": "",
            },
            Mock(status_code=200),
        ),
    ):
        result = runner.invoke(
            cli, ["diff", "wf.1", "wf.2", "-t", "000000"], color=True
        )
    assert "\x1b[31m-a\x1b[0m\n\n context\n\x1b[32m+b\x1b[0m\n" in result.output


def test_workflow_diff_shows_sections_in_fixed_order(client_config):
    """Sections show alphabetically, with the workflow section last."""
    result = _run_diff(
        client_config,
        {
            "reana_specification": {
                "workflow": ["-{'type': 'serial'}", "+{'type': 'yadage'}"],
                "outputs": [],
                "zeta": ["-1", "+2"],
                "inputs": ["@@ -1 +1 @@", "-100000", "+200000"],
            },
            "workspace_listing": "Only in wf.1: code\n",
        },
    )
    assert result.exit_code == 1, result.output
    assert "==> Differences in workflow inputs\n@@ -1 +1 @@\n-100000\n" in result.output
    headings = [line for line in result.output.splitlines() if line.startswith("==>")]
    assert headings == [
        "==> Differences in workflow inputs",
        "==> Differences in workflow zeta",
        "==> Differences in workflow specification",
        "==> Differences in workflow workspace",
    ]
    assert "+{'type': 'yadage'}" in result.output
    assert "Only in wf.1: code" in result.output


@pytest.mark.parametrize(
    "specification",
    [{"inputs": [], "workflow": []}, {}],
    ids=["empty sections", "no sections"],
)
def test_workflow_diff_without_differences(client_config, specification):
    """Identical runs say what was compared, and exit with 0."""
    result = _run_diff(
        client_config,
        {
            "reana_specification": specification,
            "workspace_listing": "",
            "workspace_warnings": [],
        },
    )
    assert result.exit_code == 0, result.output
    assert result.output == (
        "Workflow runs wf.1 and wf.2 have identical specifications and workspaces.\n"
    )


@pytest.mark.parametrize(
    "workspace_listing, warnings",
    [("", ["Cannot compare wf.1/a and wf.2/a: Permission denied."]), (None, [])],
    ids=["incomplete", "not compared"],
)
def test_workflow_diff_without_summary_for_incomplete_comparisons(
    client_config, streams_runner, workspace_listing, warnings
):
    """An incomplete comparison only says that the specifications are equal."""
    result = _run_diff(
        client_config,
        {
            "reana_specification": {"inputs": []},
            "workspace_listing": workspace_listing,
            "workspace_warnings": warnings,
        },
        streams_runner,
    )
    assert result.exit_code == 2, result.output
    assert result.stdout == "No differences in REANA specifications.\n"


def test_workflow_diff_shows_empty_lines(client_config):
    """An empty diff line shows as an empty line."""
    result = _run_diff(
        client_config,
        {
            "reana_specification": {"inputs": ["-a", "", "+b"]},
            "workspace_listing": "",
        },
    )
    assert result.exit_code == 1, result.output
    assert "-a\n\n+b\n" in result.output


@pytest.mark.parametrize(
    "response, exit_code",
    [
        ({"reana_specification": {"inputs": []}, "workspace_listing": ""}, 0),
        ({"reana_specification": {"inputs": ["-a", "+b"]}, "workspace_listing": ""}, 1),
        (
            {"reana_specification": {"inputs": []}, "workspace_listing": "Only in a\n"},
            1,
        ),
        (
            {
                "reana_specification": {"inputs": []},
                "workspace_listing": "",
                "workspace_warnings": ["Cannot compare a and b: Permission denied."],
            },
            2,
        ),
        (
            {
                "reana_specification": {"inputs": ["-a", "+b"]},
                "workspace_listing": "Only in a\n",
                "workspace_warnings": ["A further 2 warnings were omitted."],
            },
            2,
        ),
        (
            {
                "reana_specification": {"inputs": []},
                "workspace_listing": None,
                "workspace_warnings": ["Workspace of wf.2 does not exist."],
            },
            2,
        ),
        ({"reana_specification": {"inputs": []}, "workspace_listing": None}, 2),
    ],
    ids=[
        "identical",
        "specification",
        "workspace",
        "incomplete",
        "incomplete with differences",
        "not compared",
        "not compared without warnings",
    ],
)
def test_workflow_diff_exit_status_tells_whether_workflows_differ(
    client_config, response, exit_code
):
    """``diff`` exits with 0 for identical workflows and 1 for differences."""
    result = _run_diff(client_config, response)
    assert result.exit_code == exit_code, result.output


def test_workflow_diff_exits_with_2_on_server_errors(client_config):
    """An error from the server exits with 2, as ``diff`` does on trouble."""
    runner = CliRunner(env=client_config("localhost"))
    with runner.isolation(), patch(
        "reana_client.api.client.diff_workflows",
        side_effect=Exception("Workflow wf.2 does not exist."),
    ):
        result = runner.invoke(cli, ["diff", "wf.1", "wf.2", "-t", "000000"])
    assert result.exit_code == 2, result.output
    assert "Workflow wf.2 does not exist." in result.output


def test_workflow_diff_exits_with_2_without_server(tmp_path):
    """A missing server, found before the command runs, also exits with 2."""
    runner = CliRunner(env={"REANA_CLIENT_CONFIG": str(tmp_path / "reana-client.json")})
    result = runner.invoke(cli, ["diff", "wf.1", "wf.2", "-t", "000000"])
    assert result.exit_code == 2, result.output


def test_workflow_diff_exits_with_2_for_a_missing_workflow_name(client_config):
    """An empty workflow name, refused while parsing arguments, exits with 2."""
    runner = CliRunner(env=client_config("localhost"))
    result = runner.invoke(cli, ["diff", "", "wf.2", "-t", "000000"])
    assert result.exit_code == 2, result.output
    assert "Workflow name must be provided" in result.output


def test_workflow_diff_separates_workspace_section(client_config, monkeypatch):
    """One empty line separates the specification and workspace sections."""
    monkeypatch.setenv("NO_COLOR", "1")
    result = _run_diff(
        client_config,
        {
            "reana_specification": {"inputs": ["-a", "+b"]},
            "workspace_listing": "Only in wf.1: code\n",
        },
    )
    assert result.output == (
        "==> Differences in workflow inputs\n"
        "-a\n"
        "+b\n"
        "\n"
        "==> Differences in workflow workspace\n"
        "Only in wf.1: code\n"
    )


def test_workflow_diff_exits_with_2_for_retired_environment(client_config):
    """The check of retired variables, made before ``diff`` runs, exits with 2."""
    env = {**client_config("localhost"), "REANA_SERVER_URL": "https://old"}
    result = CliRunner(env=env).invoke(cli, ["diff", "wf.1", "wf.2", "-t", "000"])
    assert result.exit_code == 2, result.output
    assert "REANA_SERVER_URL" in result.output
    result = CliRunner(env=env).invoke(cli, ["list", "-t", "000"])
    assert result.exit_code == 1, result.output


def test_workflow_diff_exits_with_130_when_interrupted(client_config):
    """An interrupted comparison exits with the status of SIGINT."""
    runner = CliRunner(env=client_config("localhost"))
    with runner.isolation(), patch(
        "reana_client.api.client.diff_workflows", side_effect=KeyboardInterrupt
    ):
        result = runner.invoke(cli, ["diff", "wf.1", "wf.2", "-t", "000000"])
    assert result.exit_code == 130, result.output
    assert "Aborted!" in result.output


def test_workflow_diff_shows_workspace_warnings_after_differences(
    client_config, monkeypatch, streams_runner
):
    """Differences go to standard output, and warnings to standard error."""
    monkeypatch.setenv("NO_COLOR", "1")
    result = _run_diff(
        client_config,
        {
            "reana_specification": {"inputs": []},
            "workspace_listing": "Only in wf.1: code\n",
            "workspace_warnings": [
                "Cannot compare wf.1/a and wf.2/a: Permission denied."
            ],
        },
        streams_runner,
    )
    assert result.exit_code == 2, result.output
    assert result.stdout == (
        "No differences in REANA specifications.\n"
        "\n"
        "==> Differences in workflow workspace\n"
        "Only in wf.1: code\n"
    )
    assert "Cannot compare wf.1/a and wf.2/a: Permission denied." in result.stderr


@pytest.mark.parametrize(
    "warnings, expected",
    [
        (["Workspace of wf.2 does not exist."], "Workspace of wf.2 does not exist."),
        ([], "The workspaces could not be compared."),
    ],
    ids=["with warnings", "without warnings"],
)
def test_workflow_diff_shows_no_workspace_section_when_not_compared(
    client_config, monkeypatch, streams_runner, warnings, expected
):
    """A workspace comparison that did not happen shows only its warnings."""
    monkeypatch.setenv("NO_COLOR", "1")
    result = _run_diff(
        client_config,
        {
            "reana_specification": {"inputs": ["-a", "+b"]},
            "workspace_listing": None,
            "workspace_warnings": warnings,
        },
        streams_runner,
    )
    assert result.exit_code == 2, result.output
    assert result.stdout == "==> Differences in workflow inputs\n-a\n+b\n"
    assert expected in result.stderr


LIST_RESPONSE = {
    "items": [
        {
            "status": status,
            "created": "2018-06-13T09:47:35.66097",
            "user": "00000000-0000-0000-0000-000000000000",
            "name": f"mytest.{number}",
            "id": f"256b25f4-4cfb-4684-b7a8-73872ef455a{number}",
            "size": {"raw": 0, "human_readable": "0 Bytes"},
        }
        for number, status in [(1, "running"), (2, "failed")]
    ]
}


def _list(streams_runner, client_config, *options):
    """Run ``list`` against two workflows and return the result."""
    runner = streams_runner(env=client_config("localhost"))
    with patch(
        "reana_client.api.client.current_rs_api_client",
        make_mock_api_client("reana-server")(
            copy.deepcopy(LIST_RESPONSE), Mock(status_code=200)
        ),
    ):
        return runner.invoke(cli, ["list", "-t", "000000", *options])


def test_format_columns_are_case_insensitive(client_config, streams_runner):
    """Select and filter format columns written in any case, each once."""
    result = _list(
        streams_runner, client_config, "--json", "--format", "NAME,Status=failed,name"
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == [{"name": "mytest", "status": "failed"}]


@pytest.mark.parametrize(
    "columns, expected",
    [
        ("NAME,name=mytest", [{"name": "mytest"}, {"name": "mytest"}]),
        ("status=running,STATUS=failed", []),
    ],
)
def test_repeated_format_column_keeps_every_row_filter(
    client_config, streams_runner, columns, expected
):
    """Apply every row filter of a column repeated in another case."""
    result = _list(streams_runner, client_config, "--json", "--format", columns)

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == expected


def test_repeated_format_column_is_shown_once(client_config, streams_runner):
    """Show a column repeated in another case once in the table."""
    result = _list(streams_runner, client_config, "--format", "NAME,name")

    assert result.exit_code == 0, result.output
    assert result.stdout.split() == ["NAME", "mytest", "mytest"]


@pytest.mark.parametrize("columns", ["nmae", "name,nmae", "size"])
@pytest.mark.parametrize("options", [[], ["--json"]], ids=["table", "json"])
def test_unknown_format_column_is_refused(
    client_config, streams_runner, columns, options
):
    """Refuse a column that the command does not show with these options."""
    result = _list(streams_runner, client_config, *options, "--format", columns)

    assert result.exit_code == 1
    assert result.stdout == ""
    column = "size" if columns == "size" else "nmae"
    assert f"Format column '{column}' is not valid." in result.stderr


@pytest.mark.parametrize(
    "column, options",
    [
        ("nmae", []),
        ("nmae", ["--json"]),
        ("size", []),
    ],
)
def test_unknown_sort_column_is_refused(client_config, streams_runner, column, options):
    """Refuse a sort column that the command does not show with these options."""
    result = _list(streams_runner, client_config, *options, "--sort", column)

    assert result.exit_code == 1
    assert result.stdout == ""
    assert f"Sort column '{column}' is not valid." in result.stderr
    assert (
        "Available columns are 'created' 'ended' 'name' 'run_number' 'started' "
        "'status'." in result.stderr
    )


def test_sort_column_shown_with_option(client_config, streams_runner):
    """Sort by a column that an option shows, written in any case."""
    result = _list(
        streams_runner,
        client_config,
        "--json",
        "--include-workspace-size",
        "--sort",
        "SIZE",
        "--format",
        "name,run_number",
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == [
        {"name": "mytest", "run_number": "1"},
        {"name": "mytest", "run_number": "2"},
    ]


def test_format_parse_error_exits(client_config, streams_runner):
    """Report a format that cannot be parsed once and exit."""
    result = _list(streams_runner, client_config, "--format", 'name="x')

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.count("No closing quotation") == 1


STATUS_WITHOUT_PROGRESS = {
    "name": "mytest.1",
    "created": "2026-12-23T00:00:00",
    "status": "created",
    "progress": {"current_command": None},
}


def _status(streams_runner, client_config, *options):
    """Run ``status`` for a workflow without progress and return the result."""
    runner = streams_runner(env=client_config("localhost"))
    with patch(
        "reana_client.api.client.get_workflow_status",
        return_value=STATUS_WITHOUT_PROGRESS,
    ):
        return runner.invoke(
            cli, ["status", "-t", "000000", "-w", "mytest.1", *options]
        )


@pytest.mark.parametrize(
    "columns, expected",
    [
        ("name,progress", [{"name": "mytest"}]),
        ("progress", [{}]),
        ("progress=1/2", []),
        ("name,progress=1/2", []),
        ("NAME,Progress", [{"name": "mytest"}]),
    ],
)
def test_status_format_with_absent_optional_column(
    client_config, streams_runner, columns, expected
):
    """Skip an optional column without value, but match no filter on it."""
    result = _status(streams_runner, client_config, "--json", "--format", columns)

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == expected


@pytest.mark.parametrize(
    "columns, expected", [("name,progress", ["NAME", "mytest"]), ("progress", [])]
)
def test_status_table_with_absent_optional_column(
    client_config, streams_runner, columns, expected
):
    """Print only the columns that have values, or nothing at all."""
    result = _status(streams_runner, client_config, "--format", columns)

    assert result.exit_code == 0, result.output
    assert result.stdout.split() == expected


@pytest.mark.parametrize(
    "options, exit_code", [([], 1), (["-v"], 0)], ids=["plain", "verbose"]
)
def test_status_format_command_needs_verbose(
    client_config, streams_runner, options, exit_code
):
    """Accept the command column only with the verbose option."""
    result = _status(
        streams_runner, client_config, *options, "--json", "--format", "command"
    )

    assert result.exit_code == exit_code, result.output
    if exit_code:
        assert "Format column 'command' is not valid." in result.stderr
    else:
        assert json.loads(result.stdout) == [{}]


@pytest.mark.parametrize("columns", ["nmae", "user_email,nmae"])
def test_share_status_refuses_unknown_format_column_without_shares(
    client_config, streams_runner, columns
):
    """Refuse an unknown column even when the workflow is not shared."""
    runner = streams_runner(env=client_config("localhost"))
    with patch(
        "reana_client.api.client.current_rs_api_client",
        make_mock_api_client("reana-server")(
            {"workflow_id": "1", "workflow_name": "test"}, Mock(status_code=200)
        ),
    ):
        result = runner.invoke(
            cli, ["share-status", "-t", "000000", "-w", "test.1", "--format", columns]
        )

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Format column 'nmae' is not valid." in result.stderr


@pytest.mark.parametrize(
    "filter_, steps, chosen_filters",
    [
        ("STEP=fitdata", ["fitdata"], {}),
        ("Compute_Backend=KUBERNETES", [], {"compute_backend": "Kubernetes"}),
        ("Status=finished", [], {"status": "finished"}),
    ],
)
def test_logs_filter_keys_are_case_insensitive(
    client_config, streams_runner, filter_, steps, chosen_filters
):
    """Accept logs filter keys written in any case."""
    runner = streams_runner(env=client_config("localhost"))
    with patch("reana_client.cli.workflow.retrieve_workflow_logs") as retrieve:
        result = runner.invoke(
            cli, ["logs", "-t", "000000", "-w", "myanalysis", "--filter", filter_]
        )

    assert result.exit_code == 0, result.output
    # Arguments: workflow, token, JSON, filters, steps, chosen filters, ...
    assert retrieve.call_args.args[4:6] == (steps, chosen_filters)


def test_delete_completes_cleanup_of_deleted_run(client_config):
    """Ask the server to delete a deleted run again, completing its cleanup."""
    runner = CliRunner(env=client_config("localhost"))
    status = {"id": "run-7-1", "name": "analysis.7.1", "status": "deleted"}
    with runner.isolation(), patch(
        "reana_client.api.client.get_workflow_status", return_value=status
    ), patch(
        "reana_client.api.client.delete_workflow", return_value={}
    ) as delete_workflow, patch(
        "reana_client.api.client.get_workflows"
    ) as get_workflows:
        result = runner.invoke(cli, ["delete", "-t", "000000", "-w", "analysis.7.1"])
    assert result.exit_code == 0, result.output
    assert (
        "Workflow run 'analysis.7.1' was already deleted; its cleanup is now complete."
        in result.output
    )
    delete_workflow.assert_called_once_with("run-7-1", False, True, "000000")
    # The server keeps a workspace that other runs still use.
    get_workflows.assert_not_called()


def test_delete_reports_failed_cleanup_of_deleted_run(client_config):
    """Report the server's message when the repeated cleanup fails again."""
    runner = CliRunner(env=client_config("localhost"))
    status = {"id": "run-7-1", "name": "analysis.7.1", "status": "deleted"}
    message = "Workflow analysis.7.1 could not be deleted completely. Please try again."
    with runner.isolation(), patch(
        "reana_client.api.client.get_workflow_status", return_value=status
    ), patch("reana_client.api.client.delete_workflow", side_effect=Exception(message)):
        result = runner.invoke(cli, ["delete", "-t", "000000", "-w", "analysis.7.1"])
    assert result.exit_code == 1
    assert message in result.output


def test_delete_requires_explicit_option_for_restart_series(client_config):
    """Refuse to delete one run of a restart series without the option."""
    runner = CliRunner(env=client_config("localhost"))
    status = {"id": "run-7-1", "name": "analysis.7.1", "status": "finished"}
    runs = [
        {"id": "run-7-1", "name": "analysis.7.1", "status": "finished"},
        {"id": "run-7-2", "name": "analysis.7.2", "status": "failed"},
    ]
    with runner.isolation(), patch(
        "reana_client.api.client.get_workflow_status", return_value=status
    ), patch("reana_client.api.client.get_workflows", return_value=runs), patch(
        "reana_client.api.client.delete_workflow"
    ) as delete_workflow:
        result = runner.invoke(cli, ["delete", "-t", "000000", "-w", "analysis.7.1"])
    assert result.exit_code == 1
    assert "part of a restart series whose runs share the same workspace" in (
        result.output
    )
    assert "--include-all-restarts" in result.output
    assert "remove the shared workspace" not in result.output
    delete_workflow.assert_not_called()


@pytest.mark.parametrize(
    "runs, expected_calls, expected_output",
    [
        (
            [{"id": "run-7-2", "name": "analysis.7.2", "status": "finished"}],
            ["run-7-1", "run-7-2"],
            "including its restarts have been deleted",
        ),
        ([], ["run-7-1"], "was already deleted; its cleanup is now complete."),
    ],
    ids=["remaining-restart", "no-remaining-restarts"],
)
def test_delete_retries_restart_series_of_deleted_run(
    client_config, runs, expected_calls, expected_output
):
    """Complete an interrupted series deletion when the command is repeated."""
    runner = CliRunner(env=client_config("localhost"))
    status = {"id": "run-7-1", "name": "analysis.7.1", "status": "deleted"}
    with runner.isolation(), patch(
        "reana_client.api.client.get_workflow_status", return_value=status
    ), patch("reana_client.api.client.get_workflows", return_value=runs), patch(
        "reana_client.api.client.delete_workflow", return_value={}
    ) as delete_workflow:
        result = runner.invoke(
            cli,
            ["delete", "-t", "000000", "-w", "analysis.7.1", "--include-all-restarts"],
        )
    assert result.exit_code == 0, result.output
    assert expected_output in result.output
    assert "Warning" not in result.output
    assert [call.args for call in delete_workflow.call_args_list] == [
        (workflow, False, True, "000000") for workflow in expected_calls
    ]


@pytest.mark.parametrize(
    "sibling_status, expected_exit_code, expected_calls",
    [("running", 1, []), ("finished", 0, ["run-7-1", "run-7-2"])],
)
def test_delete_finds_restarts_on_later_pages(
    client_config, sibling_status, expected_exit_code, expected_calls
):
    """Find the restarts of a run among all the runs of its name."""
    runner = CliRunner(env=client_config("localhost"))
    status = {"id": "run-7-1", "name": "analysis.7.1", "status": "deleted"}
    pages = {
        1: [
            {"id": "run-9", "name": "analysis.9", "status": "finished"},
            {"id": "run-8", "name": "analysis.8", "status": "finished"},
        ],
        2: [{"id": "run-7-2", "name": "analysis.7.2", "status": sibling_status}],
    }
    with runner.isolation(), patch(
        "reana_client.cli.workflow.CLI_WORKFLOWS_LIST_MAX_RESULTS", 2
    ), patch("reana_client.api.client.get_workflow_status", return_value=status), patch(
        "reana_client.api.client.get_workflows",
        side_effect=lambda **kwargs: pages.get(kwargs["page"], []),
    ) as get_workflows, patch(
        "reana_client.api.client.delete_workflow", return_value={}
    ) as delete_workflow:
        result = runner.invoke(
            cli,
            ["delete", "-t", "000000", "-w", "analysis.7.1", "--include-all-restarts"],
        )
    assert result.exit_code == expected_exit_code, result.output
    assert [call.kwargs["page"] for call in get_workflows.call_args_list] == [1, 2]
    assert [call.args[0] for call in delete_workflow.call_args_list] == expected_calls
    if sibling_status == "running":
        assert "#7.2" in result.output
