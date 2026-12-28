# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client CWL runner tests."""

import json

import pytest
from click.testing import CliRunner
from mock import Mock

from reana_client.cli.cwl_runner import cwl_runner


def _replies(values):
    """Return a mock that answers with the values, repeating the last one."""
    values = list(values)
    return Mock(
        side_effect=lambda *args, **kwargs: (
            values.pop(0) if len(values) > 1 else values[0]
        )
    )


class _TooManyPolls(BaseException):
    """Raised when the CWL runner keeps polling a workflow that has ended.

    It derives from ``BaseException``, so that the error handling of the
    runner cannot hide it.
    """


MAX_POLLS = 15


def _sleep(polls):
    """Return a mock of ``sleep`` that stops the runner after many polls."""

    def sleep(_seconds):
        polls.append(None)
        if len(polls) > MAX_POLLS:
            raise _TooManyPolls()

    return Mock(side_effect=sleep)


def _run_cwl_runner(client_config, monkeypatch, tmp_path, statuses, engine_logs):
    """Run the CWL runner against a workflow with the given statuses and logs.

    Each poll reads the next status and the next engine logs, staying at the
    last ones.

    :returns: the result of the command and the mocked logs request.
    """
    module = "reana_client.cli.cwl_runner."
    monkeypatch.setattr(module + "_import_cwltool", Mock())
    monkeypatch.setattr(module + "get_file_dependencies_obj", Mock())
    monkeypatch.setattr(module + "findfiles", Mock(return_value=[]))
    monkeypatch.setattr(module + "upload_files", Mock())
    monkeypatch.setattr(module + "sleep", _sleep([]))
    monkeypatch.setattr(
        module + "_create_cwl_workflow",
        Mock(return_value=({"workflow_name": "cwl", "workflow_id": "1"}, {})),
    )
    monkeypatch.setattr("reana_client.api.client.start_workflow", Mock())
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_status",
        _replies({"status": status} for status in statuses),
    )
    get_workflow_logs = _replies(
        {"logs": {"workflow_logs": logs, "job_logs": []}} for logs in engine_logs
    )
    monkeypatch.setattr("reana_client.api.client.get_workflow_logs", get_workflow_logs)
    workflow = tmp_path / "workflow.cwl"
    workflow.write_text("class: Workflow\n")

    result = CliRunner(env=client_config("https://reana.example.org")).invoke(
        cwl_runner, ["--quiet", "-t", "synthetic.jwt.token", str(workflow)]
    )
    assert not isinstance(result.exception, _TooManyPolls)
    return result, get_workflow_logs


OUTPUT = {"text": 'é "quoted" \\ back\nslash', "path": "/out/ü.txt"}
SUCCESS_LOGS = (
    "Running\n"
    f"FinalOutput{json.dumps(OUTPUT)}FinalOutput\n"
    "\x1b[1;30mINFO\x1b[0m Final process status is success\n"
)


@pytest.mark.parametrize(
    ("statuses", "engine_logs"),
    [
        (["running"], [SUCCESS_LOGS]),
        (["finished"], [SUCCESS_LOGS]),
        (["running", "finished"], ["Running\n", "Running\n", SUCCESS_LOGS]),
    ],
    ids=["running", "finished", "logs-stored-after-status"],
)
def test_cwl_runner_prints_the_final_output(
    client_config, monkeypatch, tmp_path, statuses, engine_logs
):
    """Print the final output of the workflow engine logs unchanged."""
    result, get_workflow_logs = _run_cwl_runner(
        client_config, monkeypatch, tmp_path, statuses, engine_logs
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout.splitlines()[-1]) == OUTPUT
    # Each poll asks for the logs of one job at most.
    assert all(call[1].get("size") == 1 for call in get_workflow_logs.call_args_list)


@pytest.mark.parametrize(
    "output",
    [
        {"path": "/tmp/FinalOutput.txt"},
        {"text": "FinalOutput"},
        {"text": "FinalOutput{}FinalOutput"},
    ],
    ids=["file-name", "word", "markers"],
)
def test_cwl_runner_prints_a_final_output_containing_the_marker(
    client_config, monkeypatch, tmp_path, output
):
    """Print the whole final output, even if it contains the marker."""
    engine_logs = (
        "FinalOutput is coming\n"
        f"FinalOutput{json.dumps(output)}FinalOutput\n"
        "INFO Final process status is success\n"
    )
    result, _ = _run_cwl_runner(
        client_config, monkeypatch, tmp_path, ["running"], [engine_logs]
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout.splitlines()[-1]) == output


@pytest.mark.parametrize(
    ("engine_logs", "exit_code"),
    [
        (
            "running workflow on context: "
            "{'workflow_parameters': {'text': 'FinalOutput{}FinalOutput'}}\n"
            f"FinalOutput{json.dumps(OUTPUT)}FinalOutput\n"
            "INFO Final process status is success\n",
            0,
        ),
        (
            "2026-12-28 21:28:55,214 | reana-workflow-engine-cwl | MainThread"
            f" | INFO | FinalOutput{json.dumps(OUTPUT)}FinalOutput\n"
            "2026-12-28 21:28:55,214 | cwltool | MainThread | INFO | "
            "Final process status is success\n",
            0,
        ),
        (
            'FinalOutput{"text": "FinalOutput{}FinalOutput"}\n'
            "INFO Final process status is success\n",
            1,
        ),
    ],
    ids=["parameters", "formatted", "missing-closing-marker"],
)
def test_cwl_runner_reads_the_final_output_from_its_own_log_line(
    client_config, monkeypatch, tmp_path, engine_logs, exit_code
):
    """Read the final output from its own log line, not from other messages."""
    result, _ = _run_cwl_runner(
        client_config, monkeypatch, tmp_path, ["running"], [engine_logs]
    )

    assert result.exit_code == exit_code, result.output
    if exit_code == 0:
        assert json.loads(result.stdout.splitlines()[-1]) == OUTPUT
    else:
        assert result.stdout == ""


@pytest.mark.parametrize("status", ["failed", "stopped", "deleted"])
@pytest.mark.parametrize(
    "engine_logs",
    [None, "Running\nKilled\n", SUCCESS_LOGS],
    ids=["no-logs", "logs", "final-output"],
)
def test_cwl_runner_stops_when_the_workflow_fails(
    client_config, monkeypatch, tmp_path, caplog, status, engine_logs
):
    """Fail when the workflow fails, whatever the engine logs contain."""
    result, get_workflow_logs = _run_cwl_runner(
        client_config, monkeypatch, tmp_path, [status], [engine_logs]
    )

    assert result.exit_code == 1, result.output
    assert get_workflow_logs.call_count <= 12
    assert f"Workflow execution failed (workflow status: {status})." in caplog.text
    assert "{" not in result.stdout


def test_cwl_runner_reports_missing_final_output(
    client_config, monkeypatch, tmp_path, caplog
):
    """Read the engine logs a few more times before giving up on the output."""
    result, get_workflow_logs = _run_cwl_runner(
        client_config, monkeypatch, tmp_path, ["finished"], ["Running\n"]
    )

    assert result.exit_code == 1, result.output
    assert get_workflow_logs.call_count == 11
    assert (
        "The workflow finished, but its CWL output could not be retrieved."
        in caplog.text
    )


def test_cwl_runner_reports_an_unsuccessful_final_process_status(
    client_config, monkeypatch, tmp_path, caplog
):
    """Fail when the engine reports a failure before the workflow status does."""
    engine_logs = (
        "FinalOutput{}FinalOutput\n"
        "\x1b[1;30mWARNING\x1b[0m "
        "\x1b[33mFinal process status is permanentFail\x1b[0m\n"
    )
    result, _ = _run_cwl_runner(
        client_config, monkeypatch, tmp_path, ["running"], [engine_logs]
    )

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert (
        "Workflow execution failed (final process status: permanentFail)."
        in caplog.text
    )


@pytest.mark.parametrize(
    ("engine_logs", "exit_code"),
    [
        (
            'FinalOutput{"text": "Final process status is permanentFail"}FinalOutput\n'
            "INFO Final process status is success\n",
            0,
        ),
        (
            'FinalOutput{"text": "Final process status is success"}FinalOutput\n'
            "2026-12-27 13:09:59,399 | cwltool | MainThread | WARNING | "
            "Final process status is permanentFail\n",
            1,
        ),
        (
            'FinalOutput{"text": "Final process status is success"}FinalOutput\n'
            "WARNING Final process status is temporaryFail\n",
            1,
        ),
    ],
    ids=["success", "permanent-fail", "temporary-fail"],
)
def test_cwl_runner_reads_the_final_process_status_of_the_engine(
    client_config, monkeypatch, tmp_path, engine_logs, exit_code
):
    """Read the final process status from its own log line, not from the output."""
    result, _ = _run_cwl_runner(
        client_config, monkeypatch, tmp_path, ["running"], [engine_logs]
    )

    assert result.exit_code == exit_code, result.output
