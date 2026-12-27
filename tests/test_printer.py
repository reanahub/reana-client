# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client printer tests."""

import os
import subprocess
import sys

import pytest

from reana_client.printer import display_detail, display_json, display_message


@pytest.mark.parametrize("indented", [False, True])
@pytest.mark.parametrize(
    ("msg_type", "on_stderr"),
    [
        (None, False),
        ("success", False),
        ("info", True),
        ("warning", True),
        ("error", True),
    ],
)
def test_display_message_streams(capsys, msg_type, on_stderr, indented):
    """Only results go to standard output, diagnostics to standard error."""
    display_message("message", msg_type=msg_type, indented=indented)
    out, err = capsys.readouterr()
    assert ("message" in err) == on_stderr
    assert ("message" in out) != on_stderr


@pytest.mark.parametrize("msg_type", [None, "success", "info", "warning", "error"])
def test_display_message_chosen_stream(capsys, msg_type):
    """Callers can choose the stream whatever the type of message."""
    display_message("to stderr", msg_type=msg_type, err=True)
    display_message("to stdout", msg_type=msg_type, err=False)
    out, err = capsys.readouterr()
    assert "to stderr" in err and "to stderr" not in out
    assert "to stdout" in out and "to stdout" not in err


@pytest.mark.parametrize(
    ("msg_type", "indented", "expected"),
    [
        ("info", False, "==> Uploading files\n"),
        ("success", False, "File code/fit.C was successfully uploaded.\n"),
        ("success", True, "  File code/fit.C was successfully uploaded.\n"),
        (None, False, "plain result\n"),
        ("warning", True, "Warning: Something odd.\n"),
        ("error", False, "Error: Something broke.\n"),
    ],
)
def test_display_message_format(capsys, monkeypatch, msg_type, indented, expected):
    """Notes are headings, results regular lines, problems labelled."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    msg = {
        "info": "Uploading files",
        "success": "File code/fit.C was successfully uploaded.",
        None: "plain result",
        "warning": "Something odd.",
        "error": "Something broke.",
    }[msg_type]
    display_message(msg, msg_type=msg_type, indented=indented)
    out, err = capsys.readouterr()
    assert out + err == expected


def test_display_message_colours_only_the_heading_line(monkeypatch):
    """Only the first line of a note is bold, and NO_COLOR disables colour."""
    import click
    from click.testing import CliRunner

    @click.command()
    def render():
        display_message("Title\nBody", msg_type="info", err=False)
        display_message("Failed.", msg_type="error", err=False)

    monkeypatch.delenv("NO_COLOR", raising=False)
    coloured = CliRunner().invoke(render, color=True).output
    assert coloured.startswith("\x1b[34m\x1b[1m==> \x1b[0m\x1b[1mTitle\x1b[0m\nBody\n")
    assert "\x1b[31m\x1b[1mError:\x1b[0m Failed.\n" in coloured
    monkeypatch.setenv("NO_COLOR", "1")
    plain = CliRunner().invoke(render, color=True).output
    assert plain == "==> Title\nBody\nError: Failed.\n"


def test_display_detail_shows_bold_label_and_regular_value(monkeypatch):
    """Details have a blue arrow, a bold label and an optionally coloured value."""
    import click
    from click.testing import CliRunner

    @click.command()
    def render():
        display_detail("Command", "echo 1")
        display_detail("Status", "failed", value_colour="red")
        display_detail("Logs")

    monkeypatch.delenv("NO_COLOR", raising=False)
    coloured = CliRunner().invoke(render, color=True).output
    arrow = "\x1b[34m\x1b[1m==> \x1b[0m"
    assert coloured == (
        f"{arrow}\x1b[1mCommand:\x1b[0m echo 1\n"
        f"{arrow}\x1b[1mStatus:\x1b[0m \x1b[31mfailed\x1b[0m\n"
        f"{arrow}\x1b[1mLogs:\x1b[0m\n"
    )
    monkeypatch.setenv("NO_COLOR", "1")
    plain = CliRunner().invoke(render, color=True).output
    assert plain == "==> Command: echo 1\n==> Status: failed\n==> Logs:\n"


def test_display_detail_without_value_has_no_trailing_space(capsys):
    """An empty value shows the label alone, as no value does."""
    display_detail("Component", "")
    display_detail("Logs")
    assert capsys.readouterr().out == "==> Component:\n==> Logs:\n"


@pytest.mark.parametrize(
    ("tty", "no_color", "expected"),
    [
        (False, None, "Error: Broke."),
        (True, None, "\x1b[31m\x1b[1mError:\x1b[0m Broke."),
        (True, "1", "Error: Broke."),
    ],
)
def test_log_messages_are_labelled_like_warnings_and_errors(
    monkeypatch, tty, no_color, expected
):
    """Log records read ``Error: ...``, coloured only on a terminal."""
    import logging

    from reana_client.cli import LabelFormatter

    monkeypatch.setattr("sys.stderr.isatty", lambda: tty)
    if no_color:
        monkeypatch.setenv("NO_COLOR", no_color)
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
    formatter = LabelFormatter("%(message)s")

    def record(level, msg):
        return logging.LogRecord("test", level, __file__, 1, msg, None, None)

    assert formatter.format(record(logging.ERROR, "Broke.")) == expected
    if not tty:
        assert formatter.format(record(logging.WARNING, "Odd.")) == "Warning: Odd."
        assert formatter.format(record(logging.INFO, "Note.")) == "Info: Note."


def test_no_color_reaches_direct_click_output_of_subcommands(monkeypatch):
    """NO_COLOR also removes colour that commands print with click.secho()."""
    import click
    from click.testing import CliRunner

    from reana_client.cli import cli

    @click.command(name="paint")
    def paint():
        click.secho("green", fg="green")

    cli.add_command(paint)
    try:
        monkeypatch.delenv("NO_COLOR", raising=False)
        assert "\x1b[" in CliRunner().invoke(cli, ["paint"], color=True).output
        monkeypatch.setenv("NO_COLOR", "1")
        plain = CliRunner().invoke(cli, ["paint"], color=True).output
        assert plain == "green\n"
    finally:
        cli.commands.pop("paint")


def test_display_json_format(capsys):
    """Test that JSON is indented, sorted and keeps characters as they are."""
    display_json(
        [{"status": "finished", "cmd": "mkdir x && cat <in >out", "name": "café"}]
    )

    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == (
        "[\n"
        "  {\n"
        '    "cmd": "mkdir x && cat <in >out",\n'
        '    "name": "café",\n'
        '    "status": "finished"\n'
        "  }\n"
        "]\n"
    )


def test_display_json_sorts_nested_keys(capsys):
    """Test that keys are sorted at every level."""
    display_json({"job_logs": {"b": {"z": 1, "a": None}, "a": {}}, "engine": ""})

    assert capsys.readouterr().out == (
        "{\n"
        '  "engine": "",\n'
        '  "job_logs": {\n'
        '    "a": {},\n'
        '    "b": {\n'
        '      "a": null,\n'
        '      "z": 1\n'
        "    }\n"
        "  }\n"
        "}\n"
    )


@pytest.mark.parametrize("encoding", ["utf-8", "ascii", "latin-1", "cp1252"])
def test_display_json_writes_utf8(encoding):
    """Test that JSON is UTF-8 whatever the encoding of standard output."""
    code = (
        "from reana_client.printer import display_json; "
        "display_json({'city': 'Genève', 'name': '東京'})"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": encoding},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.decode("utf-8") == (
        '{\n  "city": "Genève",\n  "name": "東京"\n}\n'
    )
