# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client quota CLI tests."""

import json

import pytest
from click.testing import CliRunner
from mock import patch

from reana_client.cli import cli


def _build_quota_response(quota_period_months=3, quota_period_start_at=None):
    """Return a dummy quota payload."""
    return {
        "cpu": {
            "usage": {"raw": 30, "human_readable": "30s"},
            "limit": {"raw": 1000, "human_readable": "16m 40s"},
            "health": "healthy",
            "quota_period_months": quota_period_months,
            "quota_period_start_at": quota_period_start_at,
        },
        "disk": {
            "usage": {"raw": 150, "human_readable": "150 Bytes"},
            "limit": {"raw": 0, "human_readable": "0 Bytes"},
            "health": None,
        },
    }


def test_quota_show_displays_current_cpu_period(client_config):
    """Test quota-show prints the active CPU quota window."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    quota = _build_quota_response(
        quota_period_start_at="2026-06-04T00:00:00Z",
    )

    with patch("reana_client.api.client.get_user_quota", return_value=quota):
        result = runner.invoke(
            cli,
            ["quota-show", "-t", "000000", "--resource", "cpu", "--human-readable"],
        )

    assert result.exit_code == 0
    assert (
        "30s out of 16m 40s used (3% in the period from 2026-06-04 to 2026-09-04)"
        in result.output
    )


def test_quota_show_report_usage_human_displays_cpu_period(client_config):
    """Test quota-show usage report prints the active CPU quota window."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    quota = _build_quota_response(
        quota_period_start_at="2026-06-04T00:00:00Z",
    )

    with patch("reana_client.api.client.get_user_quota", return_value=quota):
        result = runner.invoke(
            cli,
            [
                "quota-show",
                "-t",
                "000000",
                "--resource",
                "cpu",
                "--report",
                "usage",
                "--human-readable",
            ],
        )

    assert result.exit_code == 0
    assert "30s in the period from 2026-06-04 to 2026-09-04" in result.output


def test_quota_show_report_limit_human_displays_cpu_period(client_config):
    """Test quota-show limit report prints the active CPU quota window."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    quota = _build_quota_response(
        quota_period_start_at="2026-06-04T00:00:00Z",
    )

    with patch("reana_client.api.client.get_user_quota", return_value=quota):
        result = runner.invoke(
            cli,
            [
                "quota-show",
                "-t",
                "000000",
                "--resource",
                "cpu",
                "--report",
                "limit",
                "--human-readable",
            ],
        )

    assert result.exit_code == 0
    assert "16m 40s in the period from 2026-06-04 to 2026-09-04" in result.output


def test_quota_show_report_usage_human_omits_suffix_without_period(client_config):
    """Test non-periodic CPU usage report stays unchanged."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    quota = _build_quota_response(
        quota_period_months=None,
        quota_period_start_at=None,
    )

    with patch("reana_client.api.client.get_user_quota", return_value=quota):
        result = runner.invoke(
            cli,
            [
                "quota-show",
                "-t",
                "000000",
                "--resource",
                "cpu",
                "--report",
                "usage",
                "--human-readable",
            ],
        )

    assert result.exit_code == 0
    assert result.output.strip() == "30s"


def test_quota_show_report_usage_raw_omits_period_suffix(client_config):
    """Test raw CPU usage report remains script-friendly."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    quota = _build_quota_response(
        quota_period_start_at="2026-06-04T00:00:00Z",
    )

    with patch("reana_client.api.client.get_user_quota", return_value=quota):
        result = runner.invoke(
            cli,
            [
                "quota-show",
                "-t",
                "000000",
                "--resource",
                "cpu",
                "--report",
                "usage",
            ],
        )

    assert result.exit_code == 0
    assert result.output.strip() == "30"


def test_quota_show_report_usage_human_omits_suffix_for_disk(client_config):
    """Test disk usage report does not show a CPU period suffix."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    quota = _build_quota_response(
        quota_period_start_at="2026-06-04T00:00:00Z",
    )

    with patch("reana_client.api.client.get_user_quota", return_value=quota):
        result = runner.invoke(
            cli,
            [
                "quota-show",
                "-t",
                "000000",
                "--resource",
                "disk",
                "--report",
                "usage",
                "--human-readable",
            ],
        )

    assert result.exit_code == 0
    assert result.output.strip() == "150 Bytes"


def test_info_displays_cpu_quota_period_details(client_config):
    """Test info surfaces the active CPU quota period."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    info_response = {
        "compute_backends": {
            "title": "List of supported compute backends",
            "value": ["kubernetes"],
        }
    }
    quota = _build_quota_response(
        quota_period_start_at="2026-06-04T00:00:00Z",
    )

    with patch("reana_client.api.client.info", return_value=info_response), patch(
        "reana_client.api.client.get_user_quota", return_value=quota
    ):
        result = runner.invoke(cli, ["info", "-t", "000000"])

    assert result.exit_code == 0
    assert "CPU quota period in months: 3" in result.output
    assert "Current CPU quota period start: 2026-06-04" in result.output
    assert "Current CPU quota period end: 2026-09-04" in result.output


def test_info_displays_disabled_cpu_quota_period_as_zero(client_config):
    """Test info shows disabled periodic CPU accounting as zero months."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    info_response = {
        "compute_backends": {
            "title": "List of supported compute backends",
            "value": ["kubernetes"],
        }
    }
    quota = _build_quota_response(
        quota_period_months=None,
        quota_period_start_at=None,
    )

    with patch("reana_client.api.client.info", return_value=info_response), patch(
        "reana_client.api.client.get_user_quota", return_value=quota
    ):
        result = runner.invoke(cli, ["info", "-t", "000000"])

    assert result.exit_code == 0
    assert "CPU quota period in months: 0" in result.output
    assert "Current CPU quota period start:" not in result.output
    assert "Current CPU quota period end:" not in result.output


def test_info_json_includes_cpu_quota_period_details(client_config):
    """Test info JSON output includes CPU quota period metadata."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    info_response = {
        "compute_backends": {
            "title": "List of supported compute backends",
            "value": ["kubernetes"],
        }
    }
    quota = _build_quota_response(
        quota_period_start_at="2026-06-04T00:00:00Z",
    )

    with patch("reana_client.api.client.info", return_value=info_response), patch(
        "reana_client.api.client.get_user_quota", return_value=quota
    ):
        result = runner.invoke(cli, ["info", "-t", "000000", "--json"])

    assert result.exit_code == 0
    response = json.loads(result.output)
    assert response["cpu_quota_period_months"]["value"] == 3
    assert response["current_cpu_quota_period_start"]["value"] == "2026-06-04"
    assert response["current_cpu_quota_period_end"]["value"] == "2026-09-04"


@pytest.mark.parametrize("json_output", [False, True])
def test_info_json_shows_server_reply(client_config, json_output):
    """Test info JSON output keeps exactly the keys that the server sent."""
    runner = CliRunner(env=client_config("localhost"))
    server_reply = {
        "dask_enabled": {"title": "Dask workflows allowed", "value": "False"},
    }

    def info(access_token, raw=False):
        if raw:
            return dict(server_reply)
        return {**server_reply, "dask_autoscaler_enabled": None}

    quota = _build_quota_response(quota_period_months=None, quota_period_start_at=None)
    with patch("reana_client.api.client.info", side_effect=info), patch(
        "reana_client.api.client.get_user_quota", return_value=quota
    ):
        args = ["info", "-t", "000000"] + (["--json"] if json_output else [])
        result = runner.invoke(cli, args)

    assert result.exit_code == 0, result.output
    if json_output:
        response = json.loads(result.output)
        response.pop("cpu_quota_period_months")
        assert response == server_reply
    else:
        assert (
            result.output
            == "Dask workflows allowed: False\nCPU quota period in months: 0\n"
        )
