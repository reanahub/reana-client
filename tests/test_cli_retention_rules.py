# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2022, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.
"""REANA client retention rules tests."""

import json
from unittest.mock import MagicMock, patch

import pytest

from click.testing import CliRunner

from reana_client.cli import cli


@patch("reana_client.cli.retention_rules.get_workflow_retention_rules")
def test_retention_rules_list(
    mock_get_workflow_retention_rules: MagicMock, client_config
):
    """Test retention-rules-list command."""
    workflow_id = "123456"
    workflow_name = "workflow"
    access_token = "secret"
    pattern = "*.tmp"
    mock_get_workflow_retention_rules.return_value = {
        "workflow_id": workflow_id,
        "workflow_name": workflow_name,
        "retention_rules": [
            {
                "workspace_files": pattern,
                "status": "created",
                "apply_on": None,
                "retention_days": 42,
            },
        ],
    }

    runner = CliRunner(env=client_config("localhost"))
    result = runner.invoke(
        cli, ["retention-rules-list", "-w", workflow_name, "-t", access_token]
    )

    assert result.exit_code == 0
    assert pattern in result.output
    mock_get_workflow_retention_rules.assert_called_once_with(
        workflow_name, access_token
    )


@pytest.mark.parametrize("options", [[], ["--format", "apply_on,retention_days"]])
def test_retention_rules_json_preserves_null_and_zero(client_config, options):
    """Test that missing apply_on and zero retention days keep their JSON types."""
    response = {
        "retention_rules": [
            {
                "workspace_files": "*.tmp",
                "status": "created",
                "apply_on": None,
                "retention_days": 0,
            }
        ]
    }
    runner = CliRunner(env=client_config("localhost"))
    with patch(
        "reana_client.cli.retention_rules.get_workflow_retention_rules",
        return_value=response,
    ):
        result = runner.invoke(
            cli,
            [
                "retention-rules-list",
                "-w",
                "mytest.1",
                "-t",
                "000000",
                "--json",
                *options,
            ],
        )

    assert result.exit_code == 0, result.output
    rule = json.loads(result.output)[0]
    assert rule["apply_on"] is None
    assert type(rule["retention_days"]) is int
    assert rule["retention_days"] == 0
