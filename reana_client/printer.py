# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2021, 2022, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

"""reana-client output print configuration."""

import click

from reana_client.config import (
    PRINTER_COLOUR_ERROR,
    PRINTER_COLOUR_INFO,
    PRINTER_COLOUR_SUCCESS,
    PRINTER_COLOUR_WARNING,
)


def display_message(msg, msg_type=None, indented=False, err=None):
    """Display messages in console.

    Success messages and plain messages report the results of a command and
    go to standard output. Errors, warnings and notes (info) go to standard
    error, so that they do not mix with the results that programs read.

    :param msg: Message to display
    :param msg_type: Type of message (success/info/warning/error)
    :param indented: Message indented or not
    :param err: Whether to display on standard error whatever the type of
        message, for example for notes without a type or for results that
        look like errors
    :type msg: str
    :type msg_type: str
    :type indented: bool
    :type err: bool
    """
    msg_color_map = {
        "success": PRINTER_COLOUR_SUCCESS,
        "warning": PRINTER_COLOUR_WARNING,
        "error": PRINTER_COLOUR_ERROR,
        "info": PRINTER_COLOUR_INFO,
    }
    msg_color = msg_color_map.get(msg_type, "")
    if err is None:
        err = msg_type in ["error", "warning", "info"]

    if msg_type == "info":
        if indented:
            click.secho(
                "  -> {}: ".format(msg_type.upper()),
                bold=True,
                nl=False,
                err=err,
                fg=msg_color,
            )
            click.secho("{}".format(msg), err=err, nl=True)
        else:
            click.secho("==> ", bold=True, err=err, nl=False)
            click.secho("{}".format(msg), bold=True, err=err, nl=True)
    elif msg_type in ["error", "warning", "success"]:
        prefix_tpl = "  -> {}: " if indented else "==> {}: "
        click.secho(
            prefix_tpl.format(msg_type.upper()),
            bold=True,
            nl=False,
            err=err,
            fg=msg_color,
        )
        click.secho("{}".format(msg), bold=False, err=err, nl=True)
    else:
        click.secho("{}".format(msg), err=err, nl=True)
