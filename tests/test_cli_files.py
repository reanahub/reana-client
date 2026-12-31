# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client files tests."""

import hashlib
import io
import json
import os
import subprocess
import sys
import zipfile

import pytest
import requests
from click.testing import CliRunner
from mock import Mock, patch
from reana_commons.testing import make_mock_api_client
from reana_client.api.client import _raise_on_error_reply, upload_to_server
from reana_client.cli import cli
from reana_client.config import ERROR_MESSAGES
from reana_client.version import __version__


def test_list_files_server_not_reachable(tmp_path, monkeypatch):
    """Test list workflow workspace files when not connected to any cluster."""
    monkeypatch.setenv(
        "REANA_CLIENT_CONFIG", str(tmp_path / "missing-client-config.json")
    )
    monkeypatch.delenv("REANA_SERVER_URL", raising=False)
    reana_token = "000000"
    message = "No REANA server is configured."
    runner = CliRunner()
    result = runner.invoke(cli, ["ls", "-t", reana_token, "-w", "workflow.1"])
    assert result.exit_code == 1
    assert message in result.output


def test_list_files_server_no_token(monkeypatch, client_config):
    """Test list workflow workspace files when access token is not set."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    monkeypatch.setattr(
        "reana_client.cli.utils.get_access_token",
        lambda: (_ for _ in ()).throw(
            Exception(ERROR_MESSAGES["missing_access_token"])
        ),
    )
    result = runner.invoke(cli, ["ls", "-w", "workflow.1"])
    assert result.exit_code == 1
    assert ERROR_MESSAGES["missing_access_token"] in result.output


def test_list_files_ok(client_config):
    """Test list workflow workspace files successfull."""
    status_code = 200
    response = {
        "items": [
            {
                "last-modified": "string",
                "name": "string",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
            }
        ]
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
                cli, ["ls", "-t", reana_token, "--workflow", "mytest.1", "--json"]
            )
            json_response = json.loads(result.output)
            assert result.exit_code == 0
            assert isinstance(json_response, list)
            assert len(json_response) == 1
            assert json_response[0]["name"] in response["items"][0]["name"]


@pytest.mark.parametrize("size", [2590, 0, None])
@pytest.mark.parametrize("options", [[], ["--human-readable"], ["--format", "size"]])
def test_list_files_json_preserves_numeric_size(client_config, size, options):
    """Test that JSON file sizes retain numbers and missing values."""
    response = {
        "items": [
            {
                "last-modified": "2026-12-23T00:00:00Z",
                "name": "results.txt",
                "size": {"raw": size, "human_readable": "unused in JSON"},
            }
        ]
    }
    runner = CliRunner(env=client_config("localhost"))
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(response, Mock(status_code=200)),
        ):
            result = runner.invoke(
                cli,
                ["ls", "-t", "000000", "--workflow", "mytest.1", "--json", *options],
            )

    assert result.exit_code == 0, result.output
    files = json.loads(result.output)
    assert len(files) == 1
    if "--format" not in options:
        assert files[0]["name"] == "results.txt"
    assert files[0]["size"] == size
    assert type(files[0]["size"]) is type(size)


@pytest.mark.parametrize("size", [815, 0])
def test_list_files_json_format_filters_numeric_size(client_config, size):
    """Combining column selection with a size filter retains typed JSON sizes."""
    response = {
        "items": [
            {
                "last-modified": "2026-12-23T00:00:00Z",
                "name": f"file-{value}.txt",
                "size": {"raw": value, "human_readable": "unused in JSON"},
            }
            for value in [815, 0, 200]
        ]
    }
    runner = CliRunner(env=client_config("localhost"))
    with patch(
        "reana_client.api.client.current_rs_api_client",
        make_mock_api_client("reana-server")(response, Mock(status_code=200)),
    ):
        result = runner.invoke(
            cli,
            [
                "ls",
                "-t",
                "000000",
                "-w",
                "myanalysis",
                "--json",
                "--format",
                f"name,size={size}",
            ],
        )

    assert result.exit_code == 0, result.output
    files = json.loads(result.output)
    assert files == [{"name": f"file-{size}.txt", "size": size}]
    assert type(files[0]["size"]) is int


@pytest.mark.parametrize(
    "options, expected_size", [([], "2590"), (["--human-readable"], "2.59 KB")]
)
def test_list_files_table_size_format(client_config, options, expected_size):
    """Test that terminal file sizes keep the requested display format."""
    response = {
        "items": [
            {
                "last-modified": "2026-12-23T00:00:00Z",
                "name": "results.txt",
                "size": {"raw": 2590, "human_readable": "2.59 KB"},
            }
        ]
    }
    runner = CliRunner(env=client_config("localhost"))
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(response, Mock(status_code=200)),
        ):
            result = runner.invoke(
                cli, ["ls", "-t", "000000", "--workflow", "mytest.1", *options]
            )

    assert result.exit_code == 0, result.output
    assert "results.txt" in result.output
    assert expected_size in result.output


def test_list_files_url(client_config):
    """Test list workflow workspace files' urls."""
    status_code = 200
    response = {
        "items": [
            {
                "last-modified": "string",
                "name": "string",
                "size": {"raw": 0, "human_readable": "0 Bytes"},
            }
        ]
    }
    env = client_config("localhost")
    mock_http_response, mock_response = Mock(), Mock()
    mock_http_response.status_code = status_code
    mock_response = response
    workflow_name = "mytest"
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            result = runner.invoke(
                cli, ["ls", "-t", reana_token, "--workflow", workflow_name, "--url"]
            )
            assert result.exit_code == 0
            assert workflow_name in result.output
            assert response["items"][0]["name"] in result.output


@pytest.mark.parametrize("options", [["--json", "--url"], ["--url", "--json"]])
def test_list_files_refuses_json_with_url(options, client_config, streams_runner):
    """Test that ls refuses --json together with --url in either order."""
    runner = streams_runner(env=client_config("localhost"))
    with runner.isolation():
        with patch("reana_client.api.client.current_rs_api_client") as api:
            result = runner.invoke(
                cli, ["ls", "-t", "000000", "--workflow", "mytest", *options]
            )
    assert result.exit_code == 2
    assert "--json and --url cannot be used together" in result.stderr
    assert result.stdout == ""
    api.api.get_files.assert_not_called()


def test_download_file(client_config):
    """Test file downloading."""
    response = "Content of file to download"
    env = client_config("localhost")
    file = "dummy_file.txt"
    reana_token = "000000"
    response_md5 = hashlib.md5(response.encode("utf-8")).hexdigest()
    message = "File {0} downloaded to".format(file)
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.download_file",
            return_value=(response.encode(), file, False),
        ):
            result = runner.invoke(
                cli, ["download", "-t", reana_token, "--workflow", "mytest.1", file]
            )
            assert result.exit_code == 0
            assert os.path.isfile(file) is True
            file_md5 = hashlib.md5(open(file, "rb").read()).hexdigest()
            assert file_md5 == response_md5
            assert message in result.output
            os.remove(file)


def test_download_file_stdout(client_config):
    """Test writing a single file to stdout."""
    env = client_config("localhost")
    filename = "dummy_file.txt"
    file_content = "Content of file to download"
    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.download_file",
            return_value=(file_content.encode(), filename, False),
        ):
            result = runner.invoke(
                cli,
                [
                    "download",
                    "-t",
                    reana_token,
                    "--workflow",
                    "mytest.1",
                    filename,
                    "-o",
                    "-",
                ],
            )
            assert result.exit_code == 0
            assert result.output == file_content


def test_download_multiple_files_stdout(client_config):
    """Test writing multiple files to stdout."""
    env = client_config("localhost")
    files = [
        ("dir1/dummy1.txt", "Content of dummy1.txt"),
        ("dir1/dummy2.txt", "Content of dummy2.txt"),
    ]
    # Create zip file
    return_file = io.BytesIO()
    with zipfile.ZipFile(return_file, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for filename, content in files:
            zip_file.writestr(filename, content)

    reana_token = "000000"
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.download_file",
            return_value=(return_file.getvalue(), "files.zip", True),
        ):
            result = runner.invoke(
                cli,
                [
                    "download",
                    "-t",
                    reana_token,
                    "--workflow",
                    "mytest.1",
                    "-o",
                    "-",
                    "dir1",
                ],
            )
            assert result.exit_code == 0
            assert result.output == "".join([content for _, content in files])


def test_upload_file(create_yaml_workflow_schema, client_config):
    """Test upload file."""
    reana_token = "000000"
    file = "file.txt"
    env = client_config("https://localhost")
    message = "was successfully uploaded."
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.upload_file",
            return_value={"message": "File was successfully uploaded."},
        ) as upload:
            with runner.isolated_filesystem():
                with open(file, "w") as f:
                    f.write("test")
                with open("reana.yaml", "w") as reana_schema:
                    reana_schema.write(create_yaml_workflow_schema)
                result = runner.invoke(
                    cli, ["upload", "-t", reana_token, "--workflow", "mytest.1", file]
                )
                upload.assert_called_once()
                assert result.exit_code == 0
                assert message in result.output


def test_upload_names_the_ignored_symlink(client_config):
    """Test that the message names the symlink that is not uploaded."""
    runner = CliRunner(env=client_config("https://localhost"))
    with patch(
        "reana_client.api.client.upload_file",
        return_value={"message": "File was successfully uploaded."},
    ) as upload:
        with runner.isolated_filesystem():
            os.mkdir("data")
            with open(os.path.join("data", "names.txt"), "w") as f:
                f.write("test")
            os.symlink("names.txt", os.path.join("data", "link.txt"))
            result = runner.invoke(
                cli, ["upload", "-t", "000000", "--workflow", "mytest.1", "data"]
            )
            assert result.exit_code == 0, result.output
            assert "Ignoring symlink data/link.txt" in result.output
            upload.assert_called_once()


def test_upload_file_with_test_files_from_spec(
    get_workflow_specification_with_directory, client_config
):
    """Test upload file with test files from the specification, not from the command line."""
    reana_token = "000000"
    file = "upload-this-test.feature"
    env = client_config("https://localhost")
    runner = CliRunner(env=env)

    with patch(
        "reana_client.api.client.get_workflow_specification"
    ) as mock_specification, patch(
        "reana_client.api.client.upload_file",
        return_value={"message": "File was successfully uploaded."},
    ):
        with runner.isolated_filesystem():
            with open(file, "w") as f:
                f.write("Scenario: Test scenario")

            get_workflow_specification_with_directory["specification"]["tests"] = {
                "files": [file]
            }
            mock_specification.return_value = get_workflow_specification_with_directory
            result = runner.invoke(
                cli, ["upload", "-t", reana_token, "--workflow", "test-workflow.1"]
            )
            assert result.exit_code == 0
            assert (
                "upload-this-test.feature was successfully uploaded." in result.output
            )


def test_upload_file_reports_workspace_relative_path(client_config):
    """Test upload reports and stores files relative to the workspace."""
    env = client_config("https://localhost")
    runner = CliRunner(env=env)

    with patch(
        "reana_client.api.client.upload_file",
        return_value={"message": "File was successfully uploaded."},
    ) as upload:
        with runner.isolated_filesystem():
            os.makedirs("code")
            with open("code/hello.py", "w") as f:
                f.write("print('hello')")
            result = runner.invoke(
                cli,
                ["upload", "-t", "000000", "-w", "test-workflow.1", "code/hello.py"],
            )
            assert result.exit_code == 0, result.output
            assert "File code/hello.py was successfully uploaded." in result.output
            assert upload.call_args[0][2] == "code/hello.py"


@pytest.mark.skipif(os.name == "nt", reason="uses POSIX file system paths")
@pytest.mark.parametrize(
    "cwd, path, expected",
    [
        ("work", "work/code/hello.py", "code/hello.py"),
        ("work", "work/{tmp}/work/data.txt", "{tmp}/work/data.txt"),
        ("work", "workshop/data.txt", "{tmp}/workshop/data.txt"),
        ("/", "code/hello.py", "{tmp}/code/hello.py"),
    ],
)
def test_upload_to_server_workspace_paths(tmp_path, monkeypatch, cwd, path, expected):
    """Test upload paths that repeat or extend the current directory name."""
    tmp = str(tmp_path).lstrip("/")
    file_path = tmp_path / path.format(tmp=tmp)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text("content")
    (tmp_path / "work").mkdir(exist_ok=True)
    monkeypatch.chdir(cwd if cwd == "/" else tmp_path / cwd)

    with patch("reana_client.api.client.upload_file") as upload:
        uploaded = upload_to_server("test-workflow.1", str(file_path), "000000")

    expected = expected.format(tmp=tmp)
    assert uploaded == [expected]
    assert upload.call_args[0][2] == expected


def test_upload_to_server_relative_path(tmp_path, monkeypatch):
    """Test upload of a relative path given directly to the API client."""
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "hello.py").write_text("content")
    monkeypatch.chdir(tmp_path)

    with patch("reana_client.api.client.upload_file") as upload:
        uploaded = upload_to_server("test-workflow.1", "./code/./hello.py", "000000")

    assert uploaded == ["code/hello.py"]
    assert upload.call_args[0][2] == "code/hello.py"


def test_upload_to_server_nested_directory(tmp_path, monkeypatch):
    """Upload each file in a directory tree once and return its workspace path."""
    monkeypatch.chdir(tmp_path)
    files = ["data/index.txt", "data/run/events.csv", "data/run/plots/plot.png"]
    for name in files:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("content")

    with patch("reana_client.api.client.upload_file") as upload:
        uploaded = upload_to_server("test-workflow.1", "data", "000000")

    assert sorted(uploaded) == files
    assert sorted(call[0][2] for call in upload.call_args_list) == files


CLI_INTO_CLOSED_PIPE = """
import sys
from unittest.mock import patch
from reana_client.cli import cli

files = [
    {
        "name": "file%06d.txt" % i,
        "size": {"raw": i, "human_readable": str(i)},
        "last-modified": "2026-12-24T00:00:00",
    }
    for i in range(20000)
]
download = (b"x" * 1000000, "test.dat", False)
diff = {"reana_specification": {}, "workspace_listing": "Only in a: f\\n" * 200000}
with patch("reana_client.api.client.list_files", return_value=files), patch(
    "reana_client.api.client.download_file", return_value=download
), patch("reana_client.api.client.diff_workflows", return_value=diff):
    cli(sys.argv[1:])
"""


@pytest.mark.parametrize(
    "args",
    [
        ["ls"],
        ["ls", "--json"],
        ["download", "-o", "-", "test.dat", "more.dat"],
        ["diff", "test-workflow.1", "test-workflow.2"],
        ["--help"],
    ],
)
def test_cli_exits_quietly_when_output_reader_goes_away(client_config, args):
    """Test that ``reana-client ... | head`` ends quietly."""
    if args[0] == "diff":
        args += ["-t", "000000"]
    elif args[0] != "--help":
        args += ["-t", "000000", "-w", "test-workflow.1"]
    env = {**os.environ, **client_config("https://localhost")}
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = subprocess.run(
            [sys.executable, "-c", CLI_INTO_CLOSED_PIPE] + args,
            stdout=write_end,
            stderr=subprocess.PIPE,
            env=env,
            timeout=60,
        )
    finally:
        os.close(write_end)
    assert result.returncode == 141
    assert result.stderr == b""


def test_upload_file_respect_gitignore(
    get_workflow_specification_with_directory, client_config
):
    """If .gitignore exists and is not empty, respect it's rules."""
    reana_token = "000000"
    env = client_config("https://localhost")
    runner = CliRunner(env=env)
    mock_specification = Mock(return_value=get_workflow_specification_with_directory)
    with runner.isolation():
        with patch(
            "reana_client.api.client.get_workflow_specification", mock_specification
        ), patch("reana_client.api.client.upload_file") as upload:
            with runner.isolated_filesystem():
                with open(".gitignore", "w") as f:
                    f.write("data/should_not_upload.txt\n")

                os.mkdir("data")
                with open("data/should_not_upload.txt", "w") as f:
                    f.write("This file should not be uploaded.")

                result = runner.invoke(
                    cli, ["upload", "-t", reana_token, "--workflow", "mytest.1"]
                )

                assert (
                    "==> Detected .gitignore file. Some files might get ignored."
                    in result.output
                )
                upload.assert_not_called()
                assert result.exit_code == 0


def test_upload_file_skip_empty_git_and_reana_ignore_files(
    get_workflow_specification_with_directory, client_config
):
    """If .reanaignore or .gitignore files are empty, ignore them.

    This is edge case. We do not expect this to happen.
    """
    reana_token = "000000"
    env = client_config("https://localhost")
    runner = CliRunner(env=env)
    mock_specification = Mock(return_value=get_workflow_specification_with_directory)
    with runner.isolation():
        with patch(
            "reana_client.api.client.get_workflow_specification", mock_specification
        ), patch(
            "reana_client.api.client.upload_file",
            return_value={"message": "File was successfully uploaded."},
        ) as upload:
            with runner.isolated_filesystem():
                with open(".gitignore", "w") as f:
                    f.write("\n")

                with open(".reanaignore", "w") as f:
                    f.write("\n")

                os.mkdir("data")
                with open("data/should_upload.txt", "w") as f:
                    f.write("This file should be uploaded.")

                result = runner.invoke(
                    cli, ["upload", "-t", reana_token, "--workflow", "mytest.1"]
                )

                assert (
                    "==> Detected .gitignore file. Some files might get ignored."
                    in result.output
                )
                assert (
                    "==> Detected .reanaignore file. Some files might get ignored."
                    in result.output
                )
                upload.assert_called_once()
                assert "should_upload.txt" in result.output
                assert result.exit_code == 0


def test_upload_file_respect_reanaignore_and_gitignore(
    get_workflow_specification_with_directory, client_config
):
    """Check if file upload respect both reana and git ignore files with input.directories."""
    reana_token = "000000"
    env = client_config("https://localhost")
    runner = CliRunner(env=env)
    mock_specification = Mock(return_value=get_workflow_specification_with_directory)
    with runner.isolation():
        with patch(
            "reana_client.api.client.get_workflow_specification", mock_specification
        ), patch(
            "reana_client.api.client.upload_file",
            return_value={"message": "File was successfully uploaded."},
        ):
            with runner.isolated_filesystem():
                with open(".gitignore", "w") as f:
                    f.write("data/ignored_in_gitignore.txt\n")

                with open(".reanaignore", "w") as f:
                    f.write("ignored_in_reanaignore.txt\n")

                os.mkdir("data")
                os.mkdir("data/another_directory")
                with open("data/ignored_in_gitignore.txt", "w") as f:
                    f.write("This file should not be uploaded.")

                with open("data/ignored_in_reanaignore.txt", "w") as f:
                    f.write("This file should not be uploaded.")

                with open("data/should_be_uploaded.txt", "w") as f:
                    f.write("This file will be uploaded.")

                with open("data/another_directory/should_be_uploaded.txt", "w") as f:
                    f.write("This file will be uploaded.")

                result = runner.invoke(
                    cli, ["upload", "-t", reana_token, "--workflow", "mytest.1"]
                )

                assert (
                    "==> Detected .gitignore file. Some files might get ignored."
                    in result.output
                )
                assert (
                    "==> Detected .reanaignore file. Some files might get ignored."
                    in result.output
                )
                assert "ignored_in_gitignore.txt" not in result.output
                assert "ignored_in_reanaignore.txt" not in result.output

                assert "data/should_be_uploaded.txt" in result.output
                assert "data/another_directory/should_be_uploaded.txt" in result.output
                assert result.exit_code == 0


def test_delete_file(client_config):
    """Test delete file."""
    status_code = 200
    reana_token = "000000"
    filename1 = "file1"
    filename2 = "problematic_file"
    filename2_error_message = "{} could not be deleted.".format(filename2)
    response = {
        "deleted": {filename1: {"size": 19}},
        "failed": {filename2: {"error": filename2_error_message}},
    }
    message1 = "file1 was successfully deleted"
    mock_http_response = Mock()
    mock_http_response.status_code = status_code
    mock_http_response.raw_bytes = str(response).encode()
    mock_response = response
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            with runner.isolated_filesystem():
                result = runner.invoke(
                    cli, ["rm", "-t", reana_token, "--workflow", "mytest.1", filename1]
                )
                assert result.exit_code == 1
                assert message1 in result.output
                assert filename2_error_message in result.output


def test_delete_non_existing_file(client_config):
    """Test delete non existing file."""
    status_code = 200
    reana_token = "000000"
    filename = "file11"
    response = {"deleted": {}, "failed": {}}
    message = "{} did not match any existing file.".format(filename)
    mock_http_response = Mock()
    mock_http_response.status_code = status_code
    mock_http_response.raw_bytes = str(response).encode()
    mock_response = response
    env = client_config("localhost")
    runner = CliRunner(env=env)
    with runner.isolation():
        with patch(
            "reana_client.api.client.current_rs_api_client",
            make_mock_api_client("reana-server")(mock_response, mock_http_response),
        ):
            with runner.isolated_filesystem():
                result = runner.invoke(
                    cli, ["rm", "-t", reana_token, "--workflow", "mytest.1", filename]
                )
                assert result.exit_code == 1
                assert message in result.output


def test_move_files(client_config):
    """Test move files."""
    reana_token = "000000"
    workflow = "mytest.1"
    source = "file1"
    target = "file2"

    mock_http_response = Mock()
    mock_http_response.status_code = 200
    mock_http_response.raw_bytes = "{}".encode()
    mock_client = Mock()
    mock_result = mock_client.api.move_files.return_value
    mock_result.result.return_value = ({}, mock_http_response)

    runner = CliRunner(env=client_config("localhost"))
    with runner.isolation():
        with patch("reana_client.api.client.current_rs_api_client", mock_client):
            result = runner.invoke(
                cli,
                ["mv", "-t", reana_token, "--workflow", workflow, source, target],
            )

            mock_client.api.move_files.assert_called_once_with(
                _request_options={
                    "connect_timeout": 30,
                    "timeout": 300,
                    "response_callbacks": [_raise_on_error_reply],
                    "headers": {
                        "Authorization": f"Bearer {reana_token}",
                        "User-Agent": f"reana-client/{__version__}",
                    },
                },
                source=source,
                target=target,
                workflow_id_or_name=workflow,
            )
            assert result.exit_code == 0
            assert "successfully" in result.output


def test_list_files_filter(client_config):
    """Test list workflow workspace files with filter."""
    status_code = 200
    response = {
        "items": [
            {
                "last-modified": "2021-06-14T10:20:13",
                "name": "data/names.txt",
                "size": {"human_readable": "20 Bytes", "raw": 20},
            },
        ]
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
                    "ls",
                    "-t",
                    reana_token,
                    "--workflow",
                    "mytest.1",
                    "--filter",
                    "name=names",
                    "--filter",
                    "size=20",
                    "--json",
                ],
            )
            json_response = json.loads(result.output)
            assert result.exit_code == 0
            assert isinstance(json_response, list)
            assert len(json_response) == 1
            assert "names" in json_response[0]["name"]


def test_list_disk_usage_with_valid_filter(client_config):
    """Test list disk usage info with valid filter."""
    status_code = 200
    response = {
        "disk_usage_info": [
            {
                "name": "/merge/_packtivity",
                "size": {"human_readable": "4 KiB", "raw": 4096},
            }
        ],
        "user": "00000000-0000-0000-0000-000000000000",
        "workflow_id": "7767678-766787",
        "workflow_name": "workflow",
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
                    "du",
                    "-t",
                    reana_token,
                    "--workflow",
                    "workflow.1",
                    "--filter",
                    "name=merge",
                ],
            )
            assert result.exit_code == 0
            assert "merge" in result.output
            assert "4096" in result.output


def test_list_disk_usage_with_invalid_filter(client_config):
    """Test list disk usage info with invalid filter."""
    status_code = 200
    response = {
        "disk_usage_info": [],
        "user": "00000000-0000-0000-0000-000000000000",
        "workflow_id": "7767678-766787",
        "workflow_name": "workflow",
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
                    "du",
                    "-t",
                    reana_token,
                    "--workflow",
                    "workflow.1",
                    "--filter",
                    "name=not_valid",
                ],
            )
            assert result.exit_code == 1
            assert "No files matching filter criteria." in result.output


def test_list_files_filter_with_filename(client_config):
    """Test list workflow workspace files with filter and filename."""
    status_code = 200
    response = {
        "items": [
            {
                "last-modified": "2021-06-14T10:20:14",
                "name": "workflow/cwl/helloworld-slurmcern.cwl",
                "size": {"human_readable": "965 Bytes", "raw": 965},
            },
            {
                "last-modified": "2021-06-14T10:20:14",
                "name": "workflow/cwl/helloworld-job.yml",
                "size": {"human_readable": "122 Bytes", "raw": 122},
            },
            {
                "last-modified": "2021-06-14T10:20:14",
                "name": "workflow/cwl/helloworld.cwl",
                "size": {"human_readable": "867 Bytes", "raw": 867},
            },
        ]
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
                    "ls",
                    "-t",
                    reana_token,
                    "--workflow",
                    "mytest.1",
                    "**/*.cwl",
                    "--filter",
                    "last-modified=2021-06-14",
                    "--json",
                ],
            )
            json_response = json.loads(result.output)
            assert result.exit_code == 0
            assert isinstance(json_response, list)
            assert len(json_response) == 3
            assert json_response[0]["name"] in response["items"][0]["name"]
            assert "2021-06-14" in json_response[1]["last-modified"]


def test_prune_workspace(client_config):
    """Test prune workspace files."""
    status_code = 200
    response = {
        "message": "The workspace has been correctly pruned.",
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
                    "prune",
                    "-t",
                    reana_token,
                    "--workflow",
                    "test-worflow.1",
                    "--include-outputs",
                ],
            )
            assert result.exit_code == 0
            assert response["message"] in result.output


@pytest.mark.parametrize(
    "command, function, response, success, failure",
    [
        (
            ["download", "-o", "."],
            "download_file",
            (b"content", "result.txt", False),
            "File result.txt downloaded",
            "could not be downloaded",
        ),
        (
            ["upload"],
            "upload_file",
            {"message": "OK"},
            "was successfully uploaded",
            "could not be uploaded",
        ),
        (
            ["rm"],
            "delete_file",
            {"deleted": {"result.txt": {"size": 1}}, "failed": {}},
            "File result.txt was successfully deleted",
            "could not be deleted",
        ),
    ],
)
def test_transport_failure_does_not_skip_remaining_files(
    command, function, response, success, failure, client_config, tmp_path, monkeypatch
):
    """Test that one file failing to transfer does not affect the other files."""
    env = client_config("https://reana.example.org")
    monkeypatch.chdir(tmp_path)
    for name in ("first.txt", "second.txt"):
        (tmp_path / name).write_text("content")
    mock_function = Mock(side_effect=[requests.exceptions.ReadTimeout(), response])
    with patch(f"reana_client.api.client.{function}", mock_function):
        result = CliRunner(env=env).invoke(
            cli, command + ["-t", "000000", "-w", "wf", "first.txt", "second.txt"]
        )
    assert mock_function.call_count == 2
    assert result.exit_code == 1
    assert success in result.output
    assert f"{failure}: REANA server sent no data for 5 minutes" in result.output


def test_download_rejects_parent_directory_server_file_name(client_config, tmp_path):
    """Do not let a server-supplied file name leave the output directory."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    output_directory = tmp_path / "downloads"
    output_directory.mkdir()
    outside_path = tmp_path / "outside.txt"
    with patch(
        "reana_client.api.client.get_workflow_specification",
        return_value={"specification": {"outputs": {"files": ["outputs/*"]}}},
    ), patch(
        "reana_client.api.client.download_file",
        return_value=(b"payload", "../outside.txt", False),
    ):
        result = runner.invoke(
            cli,
            [
                "download",
                "-t",
                "000000",
                "--workflow",
                "mytest.1",
                "--output-directory",
                str(output_directory),
            ],
        )

    assert result.exit_code != 0
    assert "unsafe file name" in result.output
    assert not outside_path.exists()


@pytest.mark.skipif(os.name != "nt", reason="backslash is only a separator on Windows")
def test_download_rejects_windows_backslash_parent_server_file_name(
    client_config, tmp_path
):
    """Do not reinterpret a Linux backslash name as a Windows parent path."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    output_directory = tmp_path / "downloads"
    output_directory.mkdir()
    outside_path = tmp_path / "outside.txt"
    with patch(
        "reana_client.api.client.get_workflow_specification",
        return_value={"specification": {"outputs": {"files": ["outputs/*"]}}},
    ), patch(
        "reana_client.api.client.download_file",
        return_value=(b"payload", "..\\outside.txt", False),
    ):
        result = runner.invoke(
            cli,
            [
                "download",
                "-t",
                "000000",
                "--workflow",
                "mytest.1",
                "--output-directory",
                str(output_directory),
            ],
        )

    assert result.exit_code != 0
    assert "unsafe file name" in result.output
    assert not outside_path.exists()


def test_download_keeps_nested_relative_server_file_name(client_config, tmp_path):
    """Keep legitimate nested workspace paths working."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    output_directory = tmp_path / "downloads"
    output_directory.mkdir()
    with patch(
        "reana_client.api.client.get_workflow_specification",
        return_value={"specification": {"outputs": {"files": ["results/*"]}}},
    ), patch(
        "reana_client.api.client.download_file",
        return_value=(b"payload", "results/plot.png", False),
    ):
        result = runner.invoke(
            cli,
            [
                "download",
                "-t",
                "000000",
                "--workflow",
                "mytest.1",
                "--output-directory",
                str(output_directory),
            ],
        )

    assert result.exit_code == 0
    assert (output_directory / "results" / "plot.png").read_bytes() == b"payload"


def test_download_continues_after_unsafe_file_name(client_config, tmp_path):
    """A rejected unsafe name does not stop the remaining downloads."""
    env = client_config("localhost")
    runner = CliRunner(env=env)
    output_directory = tmp_path / "downloads"
    output_directory.mkdir()
    responses = iter(
        [
            (b"payload", "../outside.txt", False),
            (b"good", "results/plot.png", False),
        ]
    )
    with patch(
        "reana_client.api.client.get_workflow_specification",
        return_value={
            "specification": {"outputs": {"files": ["outputs/*", "results/*"]}}
        },
    ), patch(
        "reana_client.api.client.download_file",
        side_effect=lambda *args, **kwargs: next(responses),
    ):
        result = runner.invoke(
            cli,
            [
                "download",
                "-t",
                "000000",
                "--workflow",
                "mytest.1",
                "--output-directory",
                str(output_directory),
            ],
        )

    assert result.exit_code != 0
    assert "unsafe file name" in result.output
    assert not (tmp_path / "outside.txt").exists()
    assert (output_directory / "results" / "plot.png").read_bytes() == b"good"


def test_content_disposition_name_is_validated_after_decoding():
    """A decoded Content-Disposition name is validated before it is used."""
    from reana_client.api.utils import get_content_disposition_filename
    from reana_client.utils import is_safe_download_file_name

    # Plain and percent-encoded (RFC 5987) parent-directory spellings decode to
    # the same unsafe name and must both be rejected; a nested name is kept.
    unsafe_headers = (
        'attachment; filename="../outside.txt"',
        "attachment; filename*=UTF-8''%2e%2e%2foutside.txt",
        'attachment; filename="/etc/passwd"',
    )
    for header in unsafe_headers:
        name = get_content_disposition_filename(header)
        assert not is_safe_download_file_name(name)

    name = get_content_disposition_filename('attachment; filename="results/plot.png"')
    assert is_safe_download_file_name(name)


def test_is_safe_download_file_name_rejects_unsafe_names():
    """Directly exercise the download-name guard on the running platform."""
    from reana_client.utils import is_safe_download_file_name

    for safe_name in ("plot.png", "results/plot.png", "a/b/c.txt"):
        assert is_safe_download_file_name(safe_name)

    for unsafe_name in (
        "",
        ".",
        "..",
        "./.",
        "a/./b.txt",
        "../outside.txt",
        "a/../../x",
        "results/../x",
        "results/",
        "results/.",
        "a//b",
        "/etc/passwd",
        "with\0nul",
    ):
        assert not is_safe_download_file_name(unsafe_name)


def test_is_safe_download_file_name_windows_rules(monkeypatch):
    """On Windows, reject backslash, drive/stream colon and reserved names."""
    import reana_client.utils as utils

    # Simulate a Windows client: the platform separator becomes a backslash.
    monkeypatch.setattr(utils.os, "sep", "\\")

    assert utils.is_safe_download_file_name("results/plot.png")
    for unsafe_name in (
        "..\\outside.txt",
        "a\\b",
        "C:\\Windows\\x",
        "C:/Windows/x",
        "C:foo",
        "foo:bar",
        "/Windows/x",
        "NUL",
        "results\\..\\x",
    ):
        assert not utils.is_safe_download_file_name(unsafe_name)


@pytest.mark.parametrize(
    "columns, exit_code", [("NAME", 0), ("nmae", 1)], ids=["upper-case", "unknown"]
)
def test_list_files_format_columns(client_config, columns, exit_code):
    """Accept format columns in any case and refuse unknown ones."""
    response = {
        "items": [
            {
                "last-modified": "2026-12-23T00:00:00Z",
                "name": "data.txt",
                "size": {"raw": 4, "human_readable": "4 Bytes"},
            }
        ]
    }
    runner = CliRunner(env=client_config("localhost"))
    with patch(
        "reana_client.api.client.current_rs_api_client",
        make_mock_api_client("reana-server")(response, Mock(status_code=200)),
    ):
        result = runner.invoke(
            cli,
            ["ls", "-t", "000000", "-w", "myanalysis", "--json", "--format", columns],
        )

    assert result.exit_code == exit_code, result.output
    if exit_code == 0:
        assert json.loads(result.output) == [{"name": "data.txt"}]
    else:
        assert "Format column 'nmae' is not valid." in result.output
