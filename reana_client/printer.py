# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2021, 2022, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""reana-client output print configuration."""

import json
import os
import sys

import click

from reana_client.config import (
    PRINTER_COLOUR_ERROR,
    PRINTER_COLOUR_INFO,
    PRINTER_COLOUR_WARNING,
)


def display_message(msg, msg_type=None, indented=False, err=None):
    """Display messages in console.

    Notes (info) are ``==>`` headings that say what is happening; only their
    first line is bold. Success messages and plain messages are regular
    lines with the results. Warnings and errors start with ``Warning:`` and
    ``Error:``.

    Success messages and plain messages go to standard output. Errors,
    warnings and notes go to standard error, so that they do not mix with
    the results that programs read.

    :param msg: Message to display
    :param msg_type: Type of message (success/info/warning/error)
    :param indented: Whether to indent a result under the heading above it
    :param err: Whether to display on standard error whatever the type of
        message, for example for notes without a type or for results that
        look like errors
    :type msg: str
    :type msg_type: str
    :type indented: bool
    :type err: bool
    """
    if err is None:
        err = msg_type in ["error", "warning", "info"]
    # Click does not honour NO_COLOR by itself.
    color = False if os.environ.get("NO_COLOR") else None

    if msg_type == "info":
        title, newline, body = str(msg).partition("\n")
        line = (
            click.style("==> ", fg=PRINTER_COLOUR_INFO, bold=True)
            + click.style(title, bold=True)
            + newline
            + body
        )
    elif msg_type in ["error", "warning"]:
        label, colour = {
            "error": ("Error", PRINTER_COLOUR_ERROR),
            "warning": ("Warning", PRINTER_COLOUR_WARNING),
        }[msg_type]
        line = click.style(f"{label}:", fg=colour, bold=True) + f" {msg}"
    else:
        line = f"  {msg}" if indented else str(msg)
    click.echo(line, err=err, color=color)


def display_detail(label, value=None, value_colour=None):
    """Display a labelled detail of the results on standard output.

    Details are ``==>`` lines with a bold label and a regular value, such as
    ``==> Status: finished``, so that ``grep '^==>'`` lists them together with
    the headings of a report.

    :param label: Label of the detail, without the colon
    :param value: Value of the detail, if any
    :param value_colour: Colour of the value, for example of a job status
    :type label: str
    :type value: str
    :type value_colour: str
    """
    color = False if os.environ.get("NO_COLOR") else None
    line = click.style("==> ", fg=PRINTER_COLOUR_INFO, bold=True) + click.style(
        f"{label}:", bold=True
    )
    value = "" if value is None else str(value)
    if value:
        line += " " + (click.style(value, fg=value_colour) if value_colour else value)
    click.echo(line, color=color)


def display_json(data):
    """Display data as JSON on standard output.

    Indent the JSON by two spaces, sort the keys alphabetically, and keep
    characters such as ``&``, ``<`` and accented letters as they are. Write
    UTF-8 whatever the encoding of standard output, as JSON requires.

    :param data: Data to display, such as a list or a dictionary.
    """
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    if getattr(sys.stdout, "buffer", None) is not None:
        click.echo(text.encode("utf-8"))
    else:
        display_message(text)
