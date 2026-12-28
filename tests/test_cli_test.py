# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2024, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client test tests."""

import pytest
from click.testing import CliRunner
from reana_client.cli import cli
from unittest.mock import Mock, patch

from bravado.exception import HTTPError

from reana_commons.gherkin_parser.parser import AnalysisTestStatus, TestResult
from reana_commons.gherkin_parser.errors import (
    FeatureFileError,
    StepDefinitionNotFound,
)
from dataclasses import replace

passed_test = TestResult(
    scenario="scenario1",
    error_log=None,
    result=AnalysisTestStatus.passed,
    failed_testcase=None,
    feature="Run Duration",
    checked_at="2024-01-01T00:00:00.000000",
)

failed_test = TestResult(
    scenario="scenario2",
    error_log="Test designed to fail",
    result=AnalysisTestStatus.failed,
    failed_testcase="Scenario to fail",
    feature="Run Duration",
    checked_at="2024-01-01T00:00:00.000000",
)


@patch(
    "reana_client.cli.test.get_workflow_status",
    side_effect=Exception("Workflow myanalysis does not exist"),
)
def test_test_workflow_not_found(mock_get_workflow_status, client_config):
    """Test test command when workflow is not found."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolated_filesystem():
        result = runner.invoke(
            cli,
            [
                "test",
                "-w",
                "myanalysis",
                "-n",
                "test_analysis.feature",
                "-t",
                "000000",
            ],
        )
    assert "Could not find workflow ``myanalysis``." in result.output
    assert result.exit_code == 1


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "running", "name": "myanalysis"},
)
def test_test_workflow_not_finished(mock_get_workflow_status, client_config):
    """Test test command when workflow is not finished."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            [
                "test",
                "-w",
                "myanalysis",
                "-n",
                "test_analysis.feature",
                "-t",
                "000000",
            ],
        )
        assert (
            "``myanalysis`` is running. It must be finished to run tests."
            in result.output
        )
        assert result.exit_code == 1


@pytest.mark.parametrize(
    "status_code, server_message, expected",
    [
        (
            404,
            "Workflow myanalysis does not exist.",
            "Could not find workflow ``myanalysis``.",
        ),
        (
            403,
            "User does not have the required 'reana' role.",
            "User does not have the required 'reana' role.",
        ),
        (400, "Malformed request.", "Malformed request."),
    ],
)
def test_test_workflow_lookup_errors(
    status_code, server_message, expected, client_config
):
    """Test that only an unknown workflow hides the server's explanation."""
    response = Mock(
        status_code=status_code,
        reason="Error",
        json=Mock(return_value={"message": server_message}),
    )
    api_client = Mock()
    api_client.api.get_workflow_status.return_value.result.side_effect = HTTPError(
        response
    )
    runner = CliRunner(env=client_config("localhost"))
    with runner.isolation():
        with patch("reana_client.api.client.current_rs_api_client", api_client):
            result = runner.invoke(
                cli,
                ["test", "-w", "myanalysis", "-n", "test.feature", "-t", "000000"],
            )
    assert result.output == f"Error: {expected}\n"
    assert result.exit_code == 1


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "deleted", "name": "myanalysis"},
)
def test_test_workflow_deleted(mock_get_workflow_status, client_config):
    """Test test command when workflow is deleted."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            ["test", "-w", "myanalysis", "-n", "test_analysis.feature", "-t", "000000"],
        )
        assert (
            "``myanalysis`` is deleted. It must be finished to run tests."
            in result.output
        )
        assert result.exit_code == 1


@pytest.mark.parametrize(
    "tests_section",
    [
        {},
        {"tests": None},
        {"tests": {}},
        {"tests": {"files": None}},
    ],
)
@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
def test_test_no_test_files(mock_get_workflow_status, tests_section, client_config):
    """Test test command when no test files are specified."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    specification = {"inputs": {"directories": ["data"]}, **tests_section}
    with patch(
        "reana_client.cli.test.get_workflow_specification",
        return_value={"specification": specification},
    ), runner.isolation():
        result = runner.invoke(cli, ["test", "-w", "myanalysis", "-t", "000000"])
        assert (
            "No test files specified in reana.yaml and no -n option provided."
            in result.output
        )
        assert result.exit_code == 1


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.get_workflow_specification",
    return_value={"specification": {"tests": {"files": []}}},
)
def test_test_empty_test_file_list(
    mock_get_workflow_specification, mock_get_workflow_status, client_config
):
    """Test test command when reana.yaml lists no test files."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(cli, ["test", "-w", "myanalysis", "-t", "000000"])
        assert "0 passed" in result.output
        assert result.exit_code == 0


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.get_workflow_specification",
    return_value={"specification": {"inputs": {"directories": ["data"]}}},
)
def test_test_no_test_files_with_test_file_option(
    mock_get_workflow_status, mock_get_workflow_specification, client_config
):
    """Test test command when no test files are specified in reana.yml and when the test file option is provided."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            [
                "test",
                "-w",
                "myanalysis",
                "-t",
                "000000",
                "-n",
                "test_analysis.feature",
            ],
        )
        assert "Testing file test_analysis.feature\n" in result.output


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.get_workflow_specification",
    return_value={
        "specification": {
            "tests": {"files": ["test_analysis.feature", "test_analysis2.feature"]}
        }
    },
)
def test_test_multiple_test_files_with_test_file_option(
    mock_get_workflow_status, mock_get_workflow_specification, client_config
):
    """Test test command when multiple test files are specified in reana.yml and test file option is provided.
    In this case, the test-file option should be used instead of the test files specified in reana.yml.
    """
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            [
                "test",
                "-w",
                "myanalysis",
                "-t",
                "000000",
                "-n",
                "use_this.feature",
            ],
        )
        assert "Testing file use_this.feature\n" in result.output
        assert "Testing file test_analysis.feature\n" not in result.output
        assert "Testing file test_analysis2.feature\n" not in result.output


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.get_workflow_specification",
    return_value={
        "specification": {"tests": {"files": ["use-me.feature", "me-too.feature"]}}
    },
)
@patch(
    "reana_client.cli.test.parse_and_run_tests",
    return_value=(
        "myanalysis",
        [passed_test],
    ),
)
def test_test_files_from_spec(
    mock_get_workflow_status,
    get_workflow_specification,
    mock_parse_and_run_tests,
    client_config,
):
    """Test test command when test files are specified in reana.yml."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            ["test", "-w", "myanalysis", "-t", "000000"],
        )
        assert "Testing file use-me.feature\n" in result.output
        assert "Testing file me-too.feature\n" in result.output


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.parse_and_run_tests",
    side_effect=FeatureFileError,
)
def test_test_parser_error(
    mock_get_workflow_status, mock_parse_and_run_tests, client_config
):
    """Test test command when parser error occurs."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            [
                "test",
                "-w",
                "myanalysis",
                "-t",
                "000000",
                "-n",
                "test_analysis.feature",
            ],
        )
        assert "Error parsing feature file test_analysis.feature" in result.output
        assert result.exit_code == 1


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.parse_and_run_tests",
    side_effect=FileNotFoundError,
)
def test_test_feature_file_not_found(
    mock_get_workflow_status, mock_parse_and_run_tests, client_config
):
    """Test test command when a feature file is not found."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            [
                "test",
                "-w",
                "myanalysis",
                "-t",
                "000000",
                "-n",
                "test_analysis.feature",
            ],
        )
        assert "Test file test_analysis.feature not found." in result.output
        assert result.exit_code == 1


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.parse_and_run_tests",
    return_value=(
        "myanalysis",
        [passed_test],
    ),
)
def test_test_multiple_test_files(
    mock_workflow_status, mock_parse_and_run_tests, client_config
):
    """Test test command when multiple test files are specified."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            [
                "test",
                "-w",
                "myanalysis",
                "-t",
                "000000",
                "-n",
                "test_analysis.feature",
                "-n",
                "test_analysis2.feature",
            ],
        )
        assert "Testing file test_analysis.feature\n" in result.output
        assert "Testing file test_analysis2.feature\n" in result.output


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.parse_and_run_tests",
    return_value=(
        "myanalysis",
        [passed_test, replace(passed_test, scenario="scenario2")],
    ),
)
def test_test_all_scenarios_pass(
    mock_workflow_status, mock_parse_and_run_tests, client_config
):
    """Test test command when tests pass."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolated_filesystem():
        result = runner.invoke(
            cli,
            ["test", "-w", "myanalysis", "-n", "test_analysis.feature", "-t", "000000"],
        )
        assert 'Scenario "scenario1" passed.\n' in result.output
        assert 'Scenario "scenario2" passed.\n' in result.output
        assert result.output.endswith("==> Test results\n2 passed\n")
        assert "Error:" not in result.output
        assert result.exit_code == 0


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.parse_and_run_tests",
    return_value=(
        "myanalysis",
        [replace(failed_test, scenario="scenario1"), failed_test],
    ),
)
def test_test_all_scenarios_fail(
    mock_workflow_status, mock_parse_and_run_tests, client_config
):
    """Test test command when tests fail."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        result = runner.invoke(
            cli,
            ["test", "-w", "myanalysis", "-n", "test_analysis.feature", "-t", "000000"],
        )
        assert 'Scenario "scenario1" failed.\n' in result.output
        assert "  Step: Scenario to fail\n  Reason: Test designed to fail\n" in (
            result.output
        )
        assert "passed" not in result.output
        assert result.exit_code == 1


@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
@patch(
    "reana_client.cli.test.parse_and_run_tests",
    return_value=(
        "myanalysis",
        [passed_test, failed_test],
    ),
)
def test_test_some_scenarios_pass(
    mock_workflow_status, mock_parse_and_run_tests, client_config, streams_runner
):
    """Test test command when some tests pass and some fail."""
    env = client_config("localhost")
    runner = streams_runner(env=env)
    with runner.isolated_filesystem():
        result = runner.invoke(
            cli,
            ["test", "-w", "myanalysis", "-n", "test_analysis.feature", "-t", "000000"],
        )
        # Failed scenarios are results too, so they stay on standard output.
        assert result.stdout == (
            'Scenario "scenario1" passed.\n'
            'Scenario "scenario2" failed.\n'
            "  Step: Scenario to fail\n"
            "  Reason: Test designed to fail\n"
            "1 passed, 1 failed\n"
        )
        # Headings and the closing error for each failure go to stderr.
        assert result.stderr == (
            "==> Testing file test_analysis.feature\n"
            "==> Test results\n"
            'Error: Scenario "scenario2" in test_analysis.feature failed.\n'
        )
        assert result.exit_code == 1


skipped_test = replace(
    passed_test, scenario="scenario3", result=AnalysisTestStatus.skipped
)


@pytest.mark.parametrize(
    ("results", "verdict", "exit_code"),
    [
        ([skipped_test], "1 skipped", 0),
        ([passed_test, failed_test, skipped_test], "1 passed, 1 failed, 1 skipped", 1),
    ],
)
@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
def test_test_skipped_scenarios_are_not_passes(
    mock_workflow_status, client_config, streams_runner, results, verdict, exit_code
):
    """Skipped scenarios are reported and counted as skipped, not as passed."""
    runner = streams_runner(env=client_config("localhost"))
    with patch(
        "reana_client.cli.test.parse_and_run_tests",
        return_value=("myanalysis", results),
    ):
        result = runner.invoke(
            cli,
            ["test", "-w", "myanalysis", "-n", "test_analysis.feature", "-t", "000000"],
        )
    assert 'Scenario "scenario3" skipped.\n' in result.stdout
    assert result.stdout.endswith(f"{verdict}\n")
    assert result.exit_code == exit_code


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (FileNotFoundError(), "Test file missing.feature not found."),
        (IsADirectoryError(), "Test file missing.feature cannot be read."),
        (
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
            "Test file missing.feature cannot be read.",
        ),
        (
            FeatureFileError("Bad syntax"),
            "Error parsing feature file missing.feature: Bad syntax",
        ),
        (
            StepDefinitionNotFound("No step definition found for step: Odd"),
            "Error parsing feature file missing.feature: "
            "No step definition found for step: Odd",
        ),
    ],
)
@patch(
    "reana_client.cli.test.get_workflow_status",
    return_value={"status": "finished", "name": "myanalysis"},
)
def test_test_early_exit_still_names_failed_scenarios(
    mock_workflow_status, client_config, streams_runner, error, message
):
    """A later file error keeps the errors of the scenarios that failed before."""
    runner = streams_runner(env=client_config("localhost"))
    with patch(
        "reana_client.cli.test.parse_and_run_tests",
        side_effect=[("myanalysis", [failed_test]), error],
    ):
        result = runner.invoke(
            cli,
            [
                "test",
                "-w",
                "myanalysis",
                "-n",
                "failed.feature",
                "-n",
                "missing.feature",
            ]
            + ["-t", "000000"],
        )
    assert result.stderr == (
        "==> Testing file failed.feature\n"
        "==> Testing file missing.feature\n"
        'Error: Scenario "scenario2" in failed.feature failed.\n'
        f"Error: {message}\n"
    )
    assert result.exit_code == 1
