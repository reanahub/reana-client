# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client CLI utils tests."""

import pytest

from reana_client.config import MAX_RUN_LABELS_SHOWN
from reana_client.cli.utils import (
    parse_workflow_run_number,
    get_run_number_major_key,
    format_run_number_label,
    format_run_label_list,
    SpecificationPath,
)

import json
import socket
from unittest.mock import Mock, patch

import requests

import click
import tablib
from click.testing import CliRunner

from reana_client.config import (
    ERROR_MESSAGES,
    RUN_STATUSES,
    CLI_LOGS_FOLLOW_DEFAULT_INTERVAL,
)
import reana_client.cli.utils as cli_utils


@pytest.mark.parametrize(
    "full_name, expected",
    [
        ("", (None, None, None)),
        (None, (None, None, None)),
        ("name", ("name", None, None)),
        ("name.7", ("name", "7", None)),
        ("name.7.1", ("name", "7", "1")),
        ("name.7.1.2", ("name", "7", "1.2")),
        ("my.flow.3.2", ("my.flow", "3", "2")),
        ("7.1", (None, "7", "1")),
    ],
)
def test_parse_workflow_run_number(full_name, expected):
    assert parse_workflow_run_number(full_name) == expected


@pytest.mark.parametrize(
    "full_name, expected",
    [
        ("helloworld-demo.1", "helloworld-demo.1"),
        ("helloworld-demo.1.1", "helloworld-demo.1"),
        ("helloworld-demo.1.2.3", "helloworld-demo.1"),
        ("my.flow.3.2", "my.flow.3"),
        ("name", None),
        ("", None),
        (None, None),
        ("7.1", None),  # numeric-only has no base name
    ],
)
def test_get_run_number_major_key(full_name, expected):
    assert get_run_number_major_key(full_name) == expected


@pytest.mark.parametrize(
    "full_name, expected",
    [
        ("name.7", "#7"),
        ("name.7.1", "#7.1"),
        ("name.7.1.2", "#7.1.2"),
        ("my.flow.3.2", "#3.2"),
        ("name", "name"),
        ("", ""),
    ],
)
def test_format_run_number_label(full_name, expected):
    assert format_run_number_label(full_name) == expected


def test_format_run_label_list_filters_falsy_items():
    assert format_run_label_list([None, "", "#3", "0", False]) == "#3, 0"


def test_format_run_label_list_empty_and_none():
    assert format_run_label_list([]) == ""
    assert format_run_label_list(None) == ""


def test_format_run_label_list_no_truncation():
    assert format_run_label_list(["#1", "#2"], max_labels=10) == "#1, #2"


def test_format_run_label_list_truncation():
    labels = ["#1", "#2", "#3", "#4", "#5", "#6", "#7"]
    assert (
        format_run_label_list(labels, max_labels=6) == "#1, #2, #3, #4, #5, #6, +1 more"
    )


def test_format_run_label_list_uses_default_max():
    labels = [f"#{i}" for i in range(1, MAX_RUN_LABELS_SHOWN + 3)]  # +2 beyond max
    out = format_run_label_list(labels)  # use default
    # Should include first MAX_RUN_LABELS_SHOWN labels and "+2 more"
    expected_prefix = ", ".join(labels[:MAX_RUN_LABELS_SHOWN])
    assert out == f"{expected_prefix}, +2 more"


def test_access_token_required_option_exits_when_missing(monkeypatch):
    monkeypatch.setattr(
        cli_utils,
        "get_access_token",
        lambda: (_ for _ in ()).throw(
            Exception(ERROR_MESSAGES["missing_access_token"])
        ),
    )

    @click.command()
    @cli_utils.add_access_token_options
    def cmd(access_token):
        click.echo(access_token)

    runner = CliRunner()
    result = runner.invoke(cmd, [])
    assert result.exit_code == 1
    assert ERROR_MESSAGES["missing_access_token"] in result.output


def test_access_token_required_option_accepts_cli_override(monkeypatch):
    monkeypatch.setattr(
        cli_utils,
        "get_access_token",
        lambda: (_ for _ in ()).throw(AssertionError("OIDC token must not be used")),
    )

    @click.command()
    @cli_utils.add_access_token_options
    def cmd(access_token):
        click.echo(access_token)

    runner = CliRunner()
    result = runner.invoke(cmd, ["--access-token", "jwt-token"])
    assert result.exit_code == 0
    assert result.output.strip() == "jwt-token"


def test_access_token_required_option_uses_env_when_oidc_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        cli_utils,
        "get_access_token",
        lambda: (_ for _ in ()).throw(cli_utils.AuthenticationError("not logged in")),
    )

    @click.command()
    @cli_utils.add_access_token_options
    def cmd(access_token):
        click.echo(access_token)

    runner = CliRunner(env={"REANA_ACCESS_TOKEN": "header.payload.signature"})
    result = runner.invoke(cmd, [])
    assert result.exit_code == 0
    assert result.output.strip() == "header.payload.signature"


def test_access_token_required_option_rejects_opaque_env_token(monkeypatch):
    """A legacy opaque value cannot silently shadow a valid stored login."""
    monkeypatch.setattr(
        cli_utils,
        "get_access_token",
        lambda: (_ for _ in ()).throw(AssertionError("OIDC token must not be used")),
    )

    @click.command()
    @cli_utils.add_access_token_options
    def cmd(access_token):
        click.echo(access_token)

    runner = CliRunner(env={"REANA_ACCESS_TOKEN": "opaque-token"})
    result = runner.invoke(cmd, [])

    assert result.exit_code == 1
    assert "REANA_ACCESS_TOKEN must contain a JWT" in result.output


def test_access_token_required_option_prefers_env_over_stored_login(monkeypatch):
    """The environment override wins, as the option help documents."""
    monkeypatch.setattr(cli_utils, "get_access_token", lambda: "oidc-token")

    @click.command()
    @cli_utils.add_access_token_options
    def cmd(access_token):
        click.echo(access_token)

    runner = CliRunner(env={"REANA_ACCESS_TOKEN": "header.payload.signature"})
    result = runner.invoke(cmd, [])
    assert result.exit_code == 0
    assert result.output.strip() == "header.payload.signature"


def test_access_token_reports_rejected_server_url(monkeypatch):
    """An unusable server URL is reported, not raised as a traceback."""
    monkeypatch.setattr(
        cli_utils,
        "get_access_token",
        lambda: (_ for _ in ()).throw(ValueError("REANA server URL must use HTTPS")),
    )

    @click.command()
    @cli_utils.add_access_token_options
    def cmd(access_token):
        click.echo(access_token)

    runner = CliRunner()
    result = runner.invoke(cmd, [])

    assert result.exit_code == 1
    assert "REANA server URL must use HTTPS" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_access_token_required_option_uses_oidc_by_default(monkeypatch):
    monkeypatch.setattr(cli_utils, "get_access_token", lambda: "oidc-token")

    @click.command()
    @cli_utils.add_access_token_options
    def cmd(access_token):
        click.echo(access_token)

    runner = CliRunner()
    result = runner.invoke(cmd, [])
    assert result.exit_code == 0
    assert result.output.strip() == "oidc-token"


def test_access_token_not_required_option_allows_missing(monkeypatch):
    monkeypatch.setattr(
        cli_utils,
        "get_access_token",
        Mock(side_effect=cli_utils.AuthenticationError("not signed in")),
    )

    @click.command()
    @cli_utils.add_access_token_options_not_required
    def cmd(access_token):
        click.echo(str(access_token))

    runner = CliRunner()
    result = runner.invoke(cmd, [])
    assert result.exit_code == 0
    assert "None" in result.output


def test_human_readable_or_raw_option():
    @click.command()
    @cli_utils.human_readable_or_raw_option
    def cmd(human_readable_or_raw):
        click.echo(human_readable_or_raw)

    runner = CliRunner()
    assert runner.invoke(cmd, []).output.strip() == "raw"
    assert runner.invoke(cmd, ["-h"]).output.strip() == "human_readable"
    assert runner.invoke(cmd, ["--human-readable"]).output.strip() == "human_readable"


def test_check_connection_exits_when_not_connected(monkeypatch):
    # check_connection imports get_api_url at runtime
    monkeypatch.setattr("reana_client.utils.get_api_url", lambda: None)

    @click.command()
    @cli_utils.check_connection
    def cmd():
        click.echo("OK")

    runner = CliRunner()
    result = runner.invoke(cmd, [])
    assert result.exit_code == 1
    assert "No REANA server is configured" in result.output


def test_add_workflow_option_uses_callback(monkeypatch):
    # Avoid real workflow_uuid_or_name behaviour
    monkeypatch.setattr(
        cli_utils, "workflow_uuid_or_name", lambda ctx, param, v: f"CB:{v}"
    )
    monkeypatch.delenv("REANA_WORKON", raising=False)

    @click.command()
    @cli_utils.add_workflow_option
    def cmd(workflow):
        click.echo(workflow)

    runner = CliRunner()
    result = runner.invoke(cmd, ["-w", "myflow.1"])
    assert result.exit_code == 0
    assert result.output.strip() == "CB:myflow.1"


def test_add_pagination_options_defaults():
    @click.command()
    @cli_utils.add_pagination_options
    def cmd(page, size):
        click.echo(f"{page}:{size}")

    runner = CliRunner()
    result = runner.invoke(cmd, [])
    assert result.exit_code == 0
    assert result.output.strip() == "1:None"


def test_parse_format_parameters_supports_quotes_and_commas():
    # input resembles click's multiple option tuple
    parsed = cli_utils.parse_format_parameters(
        ('name="hello world",status=finished', "size")
    )
    assert {"column_name": "name", "column_value": "hello world"} in parsed
    assert {"column_name": "status", "column_value": "finished"} in parsed
    assert {"column_name": "size", "column_value": None} in parsed


def test_parse_format_parameters_keeps_equals_signs_in_values():
    parsed = cli_utils.parse_format_parameters(("name=year=2024",))
    assert parsed == [{"column_name": "name", "column_value": "year=2024"}]


def test_parse_filter_parameters_keeps_equals_signs_in_values():
    _, search_filters = cli_utils.parse_filter_parameters(
        ("name=year=2024/data.csv",), filter_names=["name"]
    )
    assert json.loads(search_filters) == {"name": ["year=2024/data.csv"]}


def test_parse_filter_parameters_status_and_search_json():
    valid_status = "finished" if "finished" in RUN_STATUSES else RUN_STATUSES[0]
    status_filters, search_filters = cli_utils.parse_filter_parameters(
        (f"status={valid_status}", "user=alice", "user=bob"),
        filter_names=["status", "user"],
    )
    assert status_filters == [valid_status]
    assert json.loads(search_filters) == {"user": ["alice", "bob"]}


def test_parse_filter_parameters_invalid_status_exits():
    with patch.object(cli_utils, "display_message") as dm:
        with pytest.raises(SystemExit) as e:
            cli_utils.parse_filter_parameters(
                ("status=NOT_A_STATUS",), filter_names=["status"]
            )
        assert e.value.code == 1
        assert dm.called


def test_parse_filter_parameters_invalid_filter_name_exits():
    with patch.object(cli_utils, "display_message") as dm:
        with pytest.raises(SystemExit) as e:
            cli_utils.parse_filter_parameters(("nope=1",), filter_names=["status"])
        assert e.value.code == 1
        assert dm.called


def test_parse_filter_parameters_missing_equals_raises_badparameter():
    with pytest.raises(click.BadParameter):
        cli_utils.parse_filter_parameters(("status",), filter_names=["status"])


def test_format_data_filters_rows_and_columns():
    headers = ["name", "status"]
    ds = tablib.Dataset(headers=headers)
    ds.append(["a", "ok"])
    ds.append(["b", "fail"])

    parsed_filters = [{"column_name": "status", "column_value": "ok"}]
    filtered, filtered_headers = cli_utils.format_data(parsed_filters, headers, ds)

    assert filtered_headers == ["status"]
    assert filtered == [{"status": "ok"}]


@pytest.mark.parametrize(
    "value, expected, matches",
    [
        (815, "815", True),
        (0, "0", True),
        (1.5, "1.5", True),
        (["jane@example.org"], "jane@example.org", True),
        (["a@example.org", "b@example.org"], "a@example.org, b@example.org", True),
        (["a@example.org", "b@example.org"], "a@example.org", False),
        (True, "true", True),
        (False, "false", True),
        (None, "None", False),
        (None, "null", False),
        ([], "", False),
    ],
)
def test_format_data_matches_typed_values_without_changing_them(
    value, expected, matches
):
    """Value filters use display text while selected cells keep their JSON types."""
    headers = ["name", "value", "unused"]
    data = tablib.Dataset(["result", value, "hidden"], headers=headers)
    filters = [
        {"column_name": "name", "column_value": None},
        {"column_name": "value", "column_value": expected},
    ]

    filtered, columns = cli_utils.format_data(filters, headers, data)

    assert columns == ["name", "value"]
    assert filtered == ([{"name": "result", "value": value}] if matches else [])
    if matches:
        assert type(filtered[0]["value"]) is type(value)
    assert data[0][1] == value


@pytest.mark.parametrize("value", [0, False, None, []])
def test_format_data_column_selection_keeps_empty_and_false_values(value):
    """Selecting a column without a value must not filter its rows."""
    headers = ["name", "value"]
    data = tablib.Dataset(["result", value], headers=headers)

    filtered, columns = cli_utils.format_data(
        [{"column_name": "value", "column_value": None}], headers, data
    )

    assert columns == ["value"]
    assert filtered == [{"value": value}]


@pytest.mark.parametrize("format_", [(), ("status", "name")])
def test_display_formatted_output_json(capsys, format_):
    """Test that JSON rows are indented and sorted, with or without --format."""
    cli_utils.display_formatted_output(
        data=[["a", "ok", 0]],
        headers=["name", "status", "size"],
        _format=format_,
        output_format=cli_utils.JSON,
    )

    expected_row = {"name": "a", "size": 0, "status": "ok"}
    if format_:
        del expected_row["size"]
    assert capsys.readouterr().out == json.dumps([expected_row], indent=2) + "\n"


def test_display_formatted_output_table_with_format(monkeypatch):
    calls = []

    monkeypatch.setattr(
        cli_utils, "click_table_printer", lambda *a, **k: calls.append((a, k))
    )
    monkeypatch.setattr(cli_utils, "display_message", lambda *a, **k: None)

    cli_utils.display_formatted_output(
        data=[["a", "ok"], ["b", "fail"]],
        headers=["name", "status"],
        _format=("status=ok",),
        output_format=None,
    )
    assert calls, "click_table_printer should have been called"
    # printer called with filtered headers for both header args
    assert calls[0][0][0] == ["status"]


def test_format_session_uri_and_progress():
    assert (
        cli_utils.format_session_uri("https://reana", "/path", "secret with spaces")
        == "https://reana/path?token=secret+with+spaces"
    )
    assert (
        cli_utils.get_formatted_progress(
            {"total": {"total": 10}, "finished": {"total": 3}}
        )
        == "3/10"
    )
    assert cli_utils.get_formatted_progress({}) == "-/-"


def test_key_value_to_dict_valid_and_invalid():
    assert cli_utils.key_value_to_dict(None, None, ("a=1", "b=2")) == {
        "a": "1",
        "b": "2",
    }
    # Everything after the first equals sign is the value, unchanged.
    assert cli_utils.key_value_to_dict(
        None, None, ("expr=x=1,y", 'name="x"', "empty=")
    ) == {"expr": "x=1,y", "name": '"x"', "empty": ""}

    with pytest.raises(click.BadParameter, match='"b" must follow format'):
        cli_utils.key_value_to_dict(None, None, ("a=1", "b"))


def test_requires_environments_exits_when_flag_missing():
    @click.command()
    @click.option("--environments", is_flag=True, default=False)
    @click.option("--foo", is_flag=True, callback=cli_utils.requires_environments)
    def cmd(environments, foo):
        click.echo("OK")

    runner = CliRunner()
    result = runner.invoke(cmd, ["--foo"])
    assert result.exit_code == 2
    assert "requires `--environments`" in result.output

    result2 = runner.invoke(cmd, ["--environments", "--foo"])
    assert result2.exit_code == 0


def test_not_required_if_requires_one_option():
    @click.command()
    @click.option("--foo", cls=cli_utils.NotRequiredIf, not_required_if="bar")
    @click.option("--bar")
    def cmd(foo, bar):
        click.echo("OK")

    runner = CliRunner()
    res = runner.invoke(cmd, [])
    assert res.exit_code == 2
    assert "At least one of the options" in res.output

    assert runner.invoke(cmd, ["--foo", "x"]).exit_code == 0
    assert runner.invoke(cmd, ["--bar", "y"]).exit_code == 0


def _job(**fields):
    """Return a job of the logs reply, with null details by default."""
    job = {
        "id": "00000000-0000-4000-8000-000000000001",
        "job_name": None,
        "status": "finished",
        "compute_backend": None,
        "backend_job_id": None,
        "docker_img": None,
        "cmd": None,
        "logs": None,
        "started_at": None,
        "finished_at": None,
    }
    job.update(fields)
    return job


def test_output_user_friendly_logs_basic_output(capsys):
    workflow_logs = {
        "workflow_logs": "ENGINE LOG\n",
        "engine_specific": {"dag": {"nodes": ["fitdata", "réco"]}},
        "job_logs": [
            _job(
                job_name="step1",
                logs="JOB LOG\n",
                compute_backend="k8s",
                backend_job_id="backend-1",
                docker_img="img",
                cmd="echo hi",
                started_at="t0",
                finished_at="t1",
            )
        ],
        "service_logs": {},
    }
    cli_utils.output_user_friendly_logs(workflow_logs, steps=None, workflow_id="uuid")
    out = capsys.readouterr().out
    assert "Workflow engine logs" in out
    assert "Engine internal logs" in out
    assert '{\n  "dag": {\n    "nodes": [\n      "fitdata",\n      "réco"\n' in out
    assert "Job logs" in out
    assert "Step: step1" in out


def _logs_with_failed_step():
    return {
        "workflow_logs": "ENGINE LOG",
        "job_logs": [
            _job(
                job_name="fitdata",
                compute_backend="Kubernetes",
                backend_job_id="reana-run-job-1",
                docker_img="img",
                cmd="echo hi",
                status="failed",
                logs="JOB LOG",
                started_at="t0",
                finished_at="t1",
                added_by_a_newer_server="ignored",
            )
        ],
        "service_logs": {
            "dask-service": [
                {
                    "component": "scheduler",
                    "pod": None,
                    "pod_uid": None,
                    "content": "SCHED LOG",
                }
            ]
        },
        "engine_specific": None,
    }


def test_output_user_friendly_logs_keeps_grep_lines(capsys, monkeypatch):
    """``grep '^==>'`` lists the headings and the job details."""
    monkeypatch.setenv("NO_COLOR", "1")
    cli_utils.output_user_friendly_logs(
        _logs_with_failed_step(), steps=None, workflow_id="uuid"
    )
    out = capsys.readouterr().out
    assert [line for line in out.splitlines() if line.startswith("==>")] == [
        "==> Workflow engine logs",
        "==> Service logs",
        "==> Service: dask-service",
        "==> Component: scheduler",
        "==> Logs:",
        "==> Job logs",
        "==> Step: fitdata",
        "==> Workflow ID: uuid",
        "==> Compute backend: Kubernetes",
        "==> Job ID: reana-run-job-1",
        "==> Docker image: img",
        "==> Command: echo hi",
        "==> Status: failed",
        "==> Started: t0",
        "==> Finished: t1",
        "==> Logs:",
    ]


def test_output_user_friendly_logs_styles_headings_and_details(monkeypatch):
    """Headings are bold, details have bold labels, statuses are coloured."""
    monkeypatch.delenv("NO_COLOR", raising=False)

    @click.command()
    def render():
        cli_utils.output_user_friendly_logs(_logs_with_failed_step(), steps=None)

    out = CliRunner().invoke(render, color=True).output
    arrow = "\x1b[34m\x1b[1m==> \x1b[0m"
    assert f"{arrow}\x1b[1mJob logs\x1b[0m\n" in out
    assert f"{arrow}\x1b[1mStep: fitdata\x1b[0m\n" in out
    assert f"{arrow}\x1b[1mCommand:\x1b[0m echo hi\n" in out
    assert f"{arrow}\x1b[1mStatus:\x1b[0m \x1b[31mfailed\x1b[0m\n" in out
    assert "\x1b[33m" not in out


def test_output_user_friendly_logs_empty_service_logs(capsys):
    workflow_logs = {
        "workflow_logs": "ENGINE LOG\n",
        "job_logs": [],
        "service_logs": {"dask-service-123": []},
        "engine_specific": None,
    }

    cli_utils.output_user_friendly_logs(workflow_logs, steps=None)

    out = capsys.readouterr().out
    assert "Workflow engine logs" in out
    assert "Service logs" not in out
    assert "Service: dask-service-123" not in out


def test_output_user_friendly_logs_keeps_empty_logs_notes_on_stdout(capsys):
    """Notes about empty logs belong to the report, next to their headings."""
    workflow_logs = {
        "workflow_logs": "ENGINE LOG\n",
        "job_logs": [_job(job_name="step1", logs="")],
        "service_logs": {
            "dask-service-123": [
                {"component": "scheduler", "pod": None, "pod_uid": None, "content": ""}
            ]
        },
        "engine_specific": None,
    }

    cli_utils.output_user_friendly_logs(workflow_logs, steps=None)

    out, err = capsys.readouterr()
    assert "Step step1 emitted no logs." in out
    assert "Component scheduler emitted no logs." in out
    assert err == ""


def test_output_user_friendly_logs_with_null_values(capsys, monkeypatch):
    """Show the job UUID for an unnamed step and skip missing details."""
    monkeypatch.setenv("NO_COLOR", "1")
    workflow_logs = {
        "workflow_logs": None,
        "job_logs": [_job()],
        "service_logs": {
            "dask-service-123": [
                {"component": None, "pod": None, "pod_uid": None, "content": "LOG"}
            ]
        },
        "engine_specific": None,
    }

    cli_utils.output_user_friendly_logs(workflow_logs, steps=None)

    out = capsys.readouterr().out
    assert [line for line in out.splitlines() if line.startswith("==>")] == [
        "==> Service logs",
        "==> Service: dask-service-123",
        "==> Component: unknown",
        "==> Logs:",
        "==> Job logs",
        "==> Step: 00000000-0000-4000-8000-000000000001",
        "==> Status: finished",
        "==> Step 00000000-0000-4000-8000-000000000001 emitted no logs.",
    ]
    assert "None" not in out


def _logs_reply(job_logs):
    return {
        "workflow_id": "uuid",
        "workflow_name": "wf.1",
        "user": "00000000-0000-0000-0000-000000000000",
        "live_logs_enabled": False,
        "page": 1,
        "size": None,
        "total": len(job_logs),
        "has_next": False,
        "has_prev": False,
        "added_by_a_newer_server": 12345678901234567890,
        "logs": {
            "workflow_logs": "W",
            "job_logs": job_logs,
            "service_logs": {},
            "engine_specific": None,
        },
    }


def test_retrieve_workflow_logs_calls_output_user_friendly_logs(monkeypatch):
    reply = _logs_reply(
        [
            _job(id="1", job_name="s1", logs="L1", compute_backend="k8s"),
            _job(id="2", job_name="s2", logs="L2", compute_backend="htcondor"),
        ]
    )
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs", lambda *a, **k: reply
    )
    out = Mock()
    monkeypatch.setattr(cli_utils, "output_user_friendly_logs", out)

    cli_utils.retrieve_workflow_logs(
        workflow="wf",
        access_token="tok",
        json_format=False,
        filters=True,
        steps=None,
        chosen_filters={"compute_backend": "k8s"},
        available_filters={"compute_backend": "compute_backend"},
        page=None,
        size=None,
    )
    assert out.called
    filtered_logs = out.call_args[0][0]
    assert [job["id"] for job in filtered_logs["job_logs"]] == ["1"]
    assert out.call_args[1]["workflow_id"] == "uuid"


def test_retrieve_workflow_logs_json_format_prints_the_whole_reply(monkeypatch, capsys):
    """Print every field of the reply, with the client-side filters applied."""
    reply = _logs_reply(
        [
            _job(id="1", job_name="s1", status="failed"),
            _job(id="2", job_name="s2", status="finished"),
        ]
    )
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs", lambda *a, **k: reply
    )

    with pytest.raises(SystemExit) as e:
        cli_utils.retrieve_workflow_logs(
            workflow="wf",
            access_token="tok",
            json_format=True,
            filters=True,
            steps=None,
            chosen_filters={"status": "finished"},
            available_filters={"status": "status"},
        )
    assert e.value.code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["workflow_id"] == "uuid"
    assert printed["total"] == 2
    assert printed["added_by_a_newer_server"] == 12345678901234567890
    assert [job["id"] for job in printed["logs"]["job_logs"]] == ["2"]


def test_follow_workflow_logs_exits_when_finished(monkeypatch, capsys):
    # Capture emitted messages
    msgs = []

    def fake_display_message(msg, msg_type=None):
        msgs.append((msg, msg_type))

    monkeypatch.setattr(cli_utils, "display_message", fake_display_message)
    monkeypatch.setattr(cli_utils.time, "sleep", lambda *a, **k: None)

    reply = _logs_reply([])
    reply["live_logs_enabled"] = True
    reply["logs"]["workflow_logs"] = "line1\nline2\n"
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs", lambda *a, **k: reply
    )
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_status",
        lambda *a, **k: {"status": "finished"},
    )

    cli_utils.follow_workflow_logs(
        workflow="wf",
        access_token="tok",
        interval=0,  # triggers reset warning path
        steps=[],
    )

    # warning about interval reset + logs + completion info
    assert any(m[1] == "warning" for m in msgs)
    assert capsys.readouterr().out == "line1\nline2\n"
    assert any(m[1] == "info" and "has completed" in m[0] for m in msgs)


def test_follow_workflow_logs_without_engine_logs(monkeypatch, capsys):
    """Treat engine logs that were never recorded as empty."""
    msgs = []
    monkeypatch.setattr(
        cli_utils, "display_message", lambda msg, t=None: msgs.append((msg, t))
    )
    reply = _logs_reply([])
    reply["live_logs_enabled"] = True
    reply["logs"]["workflow_logs"] = None
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs", lambda *a, **k: reply
    )
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_status",
        lambda *a, **k: {"status": "finished"},
    )

    cli_utils.follow_workflow_logs(
        "wf", "tok", interval=CLI_LOGS_FOLLOW_DEFAULT_INTERVAL, steps=[]
    )
    assert capsys.readouterr().out == ""
    assert [t for _, t in msgs] == ["info"]


def test_follow_workflow_logs_of_the_step(monkeypatch, capsys):
    """Follow the latest job of the step when the reply carries other steps."""
    msgs = []
    monkeypatch.setattr(
        cli_utils, "display_message", lambda msg, t=None: msgs.append((msg, t))
    )
    reply = _logs_reply(
        [
            _job(id="1", job_name="fit", status="finished", logs="fit 1\n"),
            _job(id="2", job_name="fit", status="finished", logs="fit 2\n"),
            _job(id="3", job_name="report", status="running", logs="report\n"),
        ]
    )
    reply["live_logs_enabled"] = True
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs", lambda *a, **k: reply
    )
    monkeypatch.setattr(
        cli_utils.time, "sleep", Mock(side_effect=AssertionError("kept following"))
    )

    cli_utils.follow_workflow_logs(
        "wf", "tok", interval=CLI_LOGS_FOLLOW_DEFAULT_INTERVAL, steps=["fit"]
    )
    assert capsys.readouterr().out == "fit 2\n"
    assert [t for _, t in msgs] == ["info"]


def test_follow_workflow_logs_of_a_step_without_job(monkeypatch, capsys):
    """Stop with an error, and without polling again, when the step has no job."""
    msgs = []
    monkeypatch.setattr(
        cli_utils, "display_message", lambda msg, t=None: msgs.append((msg, t))
    )
    reply = _logs_reply([_job(id="1", job_name="fit", status="running", logs="")])
    reply["live_logs_enabled"] = True
    get_logs = Mock(return_value=reply)
    monkeypatch.setattr("reana_client.api.client.get_workflow_logs", get_logs)
    monkeypatch.setattr(
        cli_utils.time, "sleep", Mock(side_effect=AssertionError("kept following"))
    )

    with pytest.raises(SystemExit) as e:
        cli_utils.follow_workflow_logs(
            "wf", "tok", interval=CLI_LOGS_FOLLOW_DEFAULT_INTERVAL, steps=["missing"]
        )
    assert e.value.code == 1
    assert capsys.readouterr().out == ""
    assert msgs == [
        (
            "No job was found for step missing. Check the step name, "
            "or try again once the step has started.",
            "error",
        )
    ]
    assert get_logs.call_count == 1


def test_follow_workflow_logs_of_a_step_without_logs_yet(monkeypatch, capsys):
    """Keep following a job of the step that has not produced logs yet."""
    msgs = []
    monkeypatch.setattr(
        cli_utils, "display_message", lambda msg, t=None: msgs.append((msg, t))
    )
    replies = []
    for status, logs in (("running", None), ("running", ""), ("finished", "done\n")):
        reply = _logs_reply([_job(id="1", job_name="fit", status=status, logs=logs)])
        reply["live_logs_enabled"] = True
        replies.append(reply)
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs", Mock(side_effect=replies)
    )
    monkeypatch.setattr(cli_utils.time, "sleep", Mock())

    cli_utils.follow_workflow_logs(
        "wf", "tok", interval=CLI_LOGS_FOLLOW_DEFAULT_INTERVAL, steps=["fit"]
    )
    assert capsys.readouterr().out == "done\n"
    assert [t for _, t in msgs] == ["info"]


def test_follow_workflow_logs_of_the_first_step(monkeypatch, capsys):
    """Warn about additional steps and follow the first one."""
    msgs = []
    monkeypatch.setattr(
        cli_utils, "display_message", lambda msg, t=None: msgs.append((msg, t))
    )
    reply = _logs_reply(
        [
            _job(id="1", job_name="fit", status="finished", logs="fit\n"),
            _job(id="2", job_name="report", status="finished", logs="report\n"),
        ]
    )
    reply["live_logs_enabled"] = True
    get_logs = Mock(return_value=reply)
    monkeypatch.setattr("reana_client.api.client.get_workflow_logs", get_logs)

    cli_utils.follow_workflow_logs(
        "wf", "tok", interval=CLI_LOGS_FOLLOW_DEFAULT_INTERVAL, steps=["fit", "report"]
    )
    assert capsys.readouterr().out == "fit\n"
    assert msgs[0] == (
        "Only one step can be followed at a time, ignoring additional steps.",
        "warning",
    )
    assert get_logs.call_args.kwargs["steps"] == ["fit"]


def test_follow_workflow_logs_prints_new_output_as_it_is(monkeypatch, capsys):
    """Print repeated, blank and partial lines as the job logs grow."""
    msgs = []
    monkeypatch.setattr(
        cli_utils, "display_message", lambda msg, t=None: msgs.append((msg, t))
    )
    polls = [
        ("running", "tick\n"),
        ("running", "tick\ntick\n\n"),
        ("running", "tick\ntick\n\npart"),
        ("running", "tick\ntick\n\npartial line\n"),
        ("running", "rewritten\n"),
        ("finished", "rewritten\ntick\nno newline at the end"),
    ]
    replies = []
    for status, logs in polls:
        reply = _logs_reply([_job(id="1", job_name="fit", status=status, logs=logs)])
        reply["live_logs_enabled"] = True
        replies.append(reply)
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs", Mock(side_effect=replies)
    )
    monkeypatch.setattr(cli_utils.time, "sleep", Mock())

    cli_utils.follow_workflow_logs(
        "wf", "tok", interval=CLI_LOGS_FOLLOW_DEFAULT_INTERVAL, steps=["fit"]
    )
    assert capsys.readouterr().out == (
        "tick\n"
        "tick\n\n"
        "part"
        "ial line\n"
        "rewritten\n"
        "tick\nno newline at the end"
    )
    assert [t for _, t in msgs] == ["info"]


@pytest.mark.parametrize("steps", [[], ["missing"]])
def test_follow_workflow_logs_live_logs_disabled(monkeypatch, steps):
    """Stop with an error when live logs are disabled, also for unknown steps."""
    msgs = []

    monkeypatch.setattr(
        cli_utils, "display_message", lambda msg, t=None: msgs.append((msg, t))
    )
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs",
        lambda *a, **k: _logs_reply([]),
    )
    with pytest.raises(SystemExit) as e:
        cli_utils.follow_workflow_logs(
            "wf", "tok", interval=CLI_LOGS_FOLLOW_DEFAULT_INTERVAL, steps=steps
        )
    assert e.value.code == 1
    assert msgs == [
        (
            "Live logs are not enabled. "
            "Please rerun the command without the --follow flag.",
            "error",
        )
    ]


def test_log_command_params_redacts_the_access_token(caplog):
    """-l DEBUG must not write a live access token to the log."""
    import logging

    @click.command()
    @click.option("--access-token")
    @click.pass_context
    def cmd(ctx, access_token):
        cli_utils.log_command_params(ctx)

    with caplog.at_level(logging.DEBUG):
        CliRunner().invoke(cmd, ["--access-token", "header.payload.signature"])

    assert "header.payload.signature" not in caplog.text
    assert "[REDACTED]" in caplog.text


@pytest.fixture
def silent_server():
    """Return the address of a server that accepts connections but sends nothing."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    # The kernel completes connections in the backlog without accept().
    listener.listen(8)
    yield "127.0.0.1:{}".format(listener.getsockname()[1])
    listener.close()


@pytest.mark.parametrize(
    "scheme, timeout, expected",
    [
        ("http", (5, 0.2), "REANA server sent no data for 5 minutes"),
        # A TLS handshake that never completes is a connection failure.
        ("https", (0.2, 5), "The connection timed out"),
    ],
)
def test_transport_error_message_tells_stalls_from_connection_timeouts(
    scheme, timeout, expected, silent_server, monkeypatch
):
    """Test that only a server that connected and then went silent is a stall."""
    url = "{}://{}".format(scheme, silent_server)
    monkeypatch.setattr("reana_client.utils.get_api_url", lambda: url)
    with pytest.raises(requests.RequestException) as error:
        requests.get(url + "/api/you", timeout=timeout)
    assert expected in cli_utils.transport_error_message(error.value)


def test_specification_path_accepts_symlinked_directory(tmp_path):
    """Only the specification file itself must not be a symbolic link."""
    (tmp_path / "analysis").mkdir()
    (tmp_path / "analysis" / "reana.yaml").write_text("version: 0.9.0\n")
    (tmp_path / "link").symlink_to("analysis")

    path = SpecificationPath().convert(
        str(tmp_path / "link" / "reana.yaml"), None, None
    )

    assert path == str((tmp_path / "analysis" / "reana.yaml").resolve())


def test_specification_path_resolves_parent_like_the_kernel(tmp_path):
    """``link/..`` refers to the parent of the link target, as when opening."""
    (tmp_path / "analysis" / "sub").mkdir(parents=True)
    (tmp_path / "analysis" / "reana.yaml").write_text("version: 0.9.0\n")
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "link").symlink_to(tmp_path / "analysis" / "sub")

    path = SpecificationPath().convert(
        str(tmp_path / "work" / "link" / ".." / "reana.yaml"), None, None
    )

    assert path == str((tmp_path / "analysis" / "reana.yaml").resolve())


@pytest.mark.parametrize(
    "selected",
    [
        "reana.yaml",
        b"reana.yaml",
        "reana.yaml/",
        "missing/../reana.yaml",
        "specs",
        "specs-link/",
    ],
)
def test_specification_path_refuses_non_regular_files(tmp_path, monkeypatch, selected):
    """Symbolic links, directories and unreadable paths are refused."""
    (tmp_path / "reana-serial.yaml").write_text("version: 0.9.0\n")
    (tmp_path / "reana.yaml").symlink_to("reana-serial.yaml")
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs-link").symlink_to("specs")
    monkeypatch.chdir(tmp_path)

    with pytest.raises(click.BadParameter):
        SpecificationPath().convert(selected, None, None)
