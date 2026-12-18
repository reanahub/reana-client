# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""REANA client printer tests."""

import pytest

from reana_client.printer import display_message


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
