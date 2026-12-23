# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.
"""REANA command line interface client."""

import logging
import os
import sys

import click
from reana_client.cli import (
    files,
    ping,
    quotas,
    retention_rules,
    secrets,
    test,
    workflow,
)
from reana_client.utils import get_api_url
from urllib3 import disable_warnings

DEBUG_LOG_FORMAT = (
    "[%(asctime)s] p%(process)s "
    "{%(pathname)s:%(lineno)d} "
    "%(levelname)s - %(message)s"
)


class LabelFormatter(logging.Formatter):
    """Label log messages like the warnings and errors of the client."""

    COLOURS = {"WARNING": "yellow", "ERROR": "red", "CRITICAL": "red"}

    def format(self, record):
        """Prefix the message with its level, such as ``Warning:``."""
        label = f"{record.levelname.title()}:"
        colour = self.COLOURS.get(record.levelname)
        if colour and sys.stderr.isatty() and not os.environ.get("NO_COLOR"):
            label = click.style(label, fg=colour, bold=True)
        return f"{label} {super().format(record)}"


class Config(object):
    """Configuration object to share across commands."""

    def __init__(self):
        """Initialize config variables."""
        # A rejected server URL must not abort the whole CLI: `reana-client
        # login --server-url ...` is how the user recovers from one, so it has
        # to stay reachable. Commands that need a server report the problem
        # themselves when they resolve it.
        try:
            self.reana_server_url = get_api_url()
        except ValueError:
            self.reana_server_url = None


class ReanaCLI(click.Group):
    """REANA command line interface."""

    cmd_groups = [
        quotas.quota_group,
        ping.configuration_group,
        ping.server_connection_group,
        workflow.workflow_management_group,
        workflow.workflow_execution_group,
        workflow.workflow_sharing_group,
        workflow.interactive_group,
        files.files_group,
        retention_rules.retention_rules_group,
        secrets.secrets_group,
        test.test_group,
    ]

    def __init__(self, name=None, commands=None, **attrs):
        """Initialize REANA client commands."""
        disable_warnings()
        click.Group.__init__(self, name, **attrs)
        for group in ReanaCLI.cmd_groups:
            for cmd in group.commands.items():
                self.add_command(cmd=cmd[1], name=cmd[0])

    def invoke(self, ctx):
        """Keep all requests and links on one invocation's selected server."""
        from reana_client.config import connection_scope, check_retired_environment
        from reana_client.printer import display_message

        # Click does not honour NO_COLOR by itself; this reaches every
        # subcommand's direct click.secho() and click.style() output.
        if os.environ.get("NO_COLOR"):
            ctx.color = False
        protected = getattr(ctx, "_protected_args", None)
        if protected is None:  # Click before 8.2
            protected = ctx.protected_args
        arguments = list(protected) + ctx.args
        if (
            arguments
            and arguments[0] not in ("version", "help")
            and arguments[0] not in ping.server_connection_group.commands
            and "--help" not in arguments
        ):
            try:
                check_retired_environment()
            except ValueError as error:
                display_message(str(error), msg_type="error")
                ctx.exit(1)
        with connection_scope():
            return super().invoke(ctx)

    def format_commands(self, ctx, formatter):
        """Overides default click cmd display."""
        if ReanaCLI.cmd_groups:
            max_cmd_length = len(max([max(name) for name in self.list_commands(ctx)]))
            limit = formatter.width - 6 - max_cmd_length
            rows = []
            for group in ReanaCLI.cmd_groups:
                item = {"rows": []}
                item["group_help"] = group.get_short_help_str(limit)
                for command in sorted(group.commands.items()):
                    if command[1] is None:
                        continue
                    if command[1].hidden:
                        continue
                    command_help = command[1].get_short_help_str(limit)
                    item["rows"].append((command[0], command_help))
                if item["rows"]:
                    rows.append(item)
            for item in rows:
                with formatter.section(item["group_help"]):
                    formatter.write_dl(item["rows"])


@click.command(cls=ReanaCLI)
@click.option(
    "--loglevel",
    "-l",
    help="Sets log level",
    type=click.Choice(["DEBUG", "INFO", "WARNING"]),
    default="WARNING",
)
@click.pass_context
@click.pass_obj
def cli(obj, ctx, loglevel):
    """REANA client for interacting with REANA server."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter(DEBUG_LOG_FORMAT)
        if loglevel == "DEBUG"
        else LabelFormatter("%(message)s")
    )
    logging.basicConfig(handlers=[handler], level=loglevel)
    ctx.obj = obj or Config()
