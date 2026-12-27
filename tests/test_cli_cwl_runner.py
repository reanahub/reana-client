# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client CWL runner tests."""

import json

from click.testing import CliRunner
from mock import Mock

from reana_client.cli.cwl_runner import cwl_runner


def test_cwl_runner_prints_the_final_output(client_config, monkeypatch, tmp_path):
    """Print the final output of the workflow engine logs unchanged."""
    output = {"text": 'é "quoted" \\ back\nslash', "path": "/out/ü.txt"}
    engine_logs = (
        "Running\n"
        f"FinalOutput{json.dumps(output)}FinalOutput\n"
        "Final process status is success\n"
    )
    module = "reana_client.cli.cwl_runner."
    monkeypatch.setattr(module + "_import_cwltool", Mock())
    monkeypatch.setattr(module + "get_file_dependencies_obj", Mock())
    monkeypatch.setattr(module + "findfiles", Mock(return_value=[]))
    monkeypatch.setattr(module + "upload_files", Mock())
    monkeypatch.setattr(module + "sleep", Mock())
    monkeypatch.setattr(
        module + "_create_cwl_workflow",
        Mock(return_value=({"workflow_name": "cwl", "workflow_id": "1"}, {})),
    )
    monkeypatch.setattr("reana_client.api.client.start_workflow", Mock())
    monkeypatch.setattr(
        "reana_client.api.client.get_workflow_logs",
        Mock(return_value={"logs": {"workflow_logs": engine_logs, "job_logs": []}}),
    )
    workflow = tmp_path / "workflow.cwl"
    workflow.write_text("class: Workflow\n")

    result = CliRunner(env=client_config("https://reana.example.org")).invoke(
        cwl_runner, ["--quiet", "-t", "synthetic.jwt.token", str(workflow)]
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout.splitlines()[-1]) == output
