# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2018, 2019, 2020, 2021, 2022, 2024, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.
"""Common click options."""

import contextlib
import functools
import json
import logging
import os
import shlex
import socket
import stat
import sys
import time
import re
from typing import Callable, NoReturn, Optional, List, Tuple, Union, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import click
import requests
import tablib
import urllib3
from click.core import ParameterSource

from reana_commons.utils import click_table_printer

from reana_client.auth.diagnostics import connection_error
from reana_client.auth.command_login import remember_login
from reana_client.auth.oidc import AuthenticationError, get_access_token
from reana_client.auth.storage import CredentialStoreError
from reana_client.config import (
    BROKEN_PIPE_EXIT_CODE,
    INTERRUPTED_EXIT_CODE,
    ERROR_MESSAGES,
    NO_SERVER,
    RUN_STATUSES,
    JOB_STATUS_TO_MSG_COLOR,
    JSON,
    CLI_LOGS_FOLLOW_MIN_INTERVAL,
    CLI_LOGS_FOLLOW_DEFAULT_INTERVAL,
    MAX_RUN_LABELS_SHOWN,
    REPLY_TIMEOUT,
    selected_server,
    server_description,
)
from reana_client.printer import display_detail, display_json, display_message
from reana_client.utils import workflow_uuid_or_name


class SpecificationPath(click.Path):
    """Path to a REANA specification file, which must be a regular file.

    Resolve symbolic links in parent directories while preserving the selected
    specification file name, so that the client reads the specification from
    the directory where the user selected it.
    """

    def __init__(self):
        """Require an existing file; directories are not specifications."""
        super().__init__(exists=True, dir_okay=False)

    def convert(self, value, param, ctx):
        """Return the absolute path of a regular specification file."""
        path = super().convert(os.fsdecode(value), param, ctx)
        try:
            is_regular_file = stat.S_ISREG(os.lstat(path).st_mode)
        except OSError:
            is_regular_file = False
        if not is_regular_file:
            self.fail(
                "The selected REANA specification must be a regular file.", param, ctx
            )
        directory = os.path.realpath(os.path.dirname(path) or os.curdir)
        return os.path.join(directory, os.path.basename(path))


def _access_token_option_decorator(func: Callable, required: bool) -> Callable:
    """Resolve authenticated access token for click commands."""

    @click.option(
        "-t",
        "--access-token",
        envvar="REANA_ACCESS_TOKEN",
        callback=functools.partial(access_token_check, required=required),
        help="Access token of the current user. Overrides OIDC login credentials.",
    )
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


add_access_token_options = functools.partial(
    _access_token_option_decorator, required=True
)
add_access_token_options_not_required = functools.partial(
    _access_token_option_decorator, required=False
)


def human_readable_or_raw_option(func):
    """Add human readable option to click commands."""

    @click.option(
        "-h",
        "--human-readable",
        "human_readable_or_raw",
        is_flag=True,
        default=False,
        callback=lambda ctx, param, value: "human_readable" if value else "raw",
        help="Show disk size in human readable format.",
    )
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


_SENSITIVE_PARAM_NAMES = frozenset({"access_token"})


def log_command_params(ctx: click.core.Context) -> None:
    """Log the invoked command and its parameters at DEBUG level.

    Redacts parameters known to carry a credential (currently just
    ``access_token``) so ``-l DEBUG`` doesn't write a live OIDC JWT to
    stderr.
    """
    logging.debug("command: {}".format(ctx.command_path.replace(" ", ".")))
    for param, value in ctx.params.items():
        if param in _SENSITIVE_PARAM_NAMES and value:
            value = "[REDACTED]"
        logging.debug("{param}: {value}".format(param=param, value=value))


def _looks_like_jwt(token: str) -> bool:
    """Return whether a token has the three non-empty JWT compact segments."""
    segments = token.split(".")
    return len(segments) == 3 and all(segments)


def _reject_malformed_env_token(ctx, source, access_token):
    """Exit with a useful error when the environment token is not a JWT."""
    if source != ParameterSource.ENVIRONMENT or _looks_like_jwt(access_token):
        return
    display_message(
        "REANA_ACCESS_TOKEN must contain a JWT. REANA 0.95 uses OIDC login; "
        "unset an old REANA 0.9 token and run `reana-client login`, or "
        "provide a valid JWT.",
        msg_type="error",
    )
    if ctx:
        ctx.exit(1)
    sys.exit(1)


def _login_error_message(error: Exception) -> str:
    """Explain why the saved login cannot be used."""
    if not isinstance(error, (AuthenticationError, CredentialStoreError, ValueError)):
        # get_access_token()'s documented failure modes are handled below --
        # anything else reaching here is unexpected (e.g. an OSError from the
        # credential store, or a future bug). Log it before falling back to the
        # generic message, so a bug report contains the real error instead of
        # always reading "missing access token" regardless of actual cause.
        logging.error(
            "Unexpected error while resolving the access token", exc_info=error
        )
        return ERROR_MESSAGES["missing_access_token"]
    message = str(error) or ERROR_MESSAGES["missing_access_token"]
    server = selected_server()
    if isinstance(error, AuthenticationError) and server and server not in message:
        message = f"REANA server: {server_description(server)}\n{message}"
    return message


def _exit_on_login_error(error: Exception) -> NoReturn:
    """Stop a running command whose saved login can no longer be used.

    Exit instead of raising, so that commands working on many files stop at the
    first failure instead of trying to refresh the login for each of them.
    """
    display_message(_login_error_message(error), msg_type="error")
    sys.exit(1)


def access_token_check(
    ctx: click.core.Context,
    _: click.core.Option,
    access_token: Optional[str],
    required: bool,
) -> Union[str, NoReturn]:
    """Check if access token is present."""
    source = ctx.get_parameter_source("access_token") if ctx else None
    # An explicitly supplied token stays an override of any stored login, as
    # the option help promises. A legacy opaque value in the environment is
    # rejected outright rather than silently shadowing a valid OIDC login.
    if access_token and source in (
        ParameterSource.COMMANDLINE,
        ParameterSource.ENVIRONMENT,
    ):
        _reject_malformed_env_token(ctx, source, access_token)
        return access_token
    try:
        access_token = get_access_token()
    except Exception as error:
        if not required:
            return None
        _exit_on_login_error(error)
    remember_login(access_token, on_error=_exit_on_login_error)
    return access_token


def _describe_seconds(seconds: int) -> str:
    """Spell a duration in seconds out for users, in minutes where whole."""
    count, unit = (
        (seconds // 60, "minute") if seconds % 60 == 0 else (seconds, "second")
    )
    return f"{count} {unit}" if count == 1 else f"{count} {unit}s"


def _server_stopped_replying(error: requests.RequestException) -> bool:
    """Tell whether the server accepted the request but then sent no data."""
    causes, pending, seen = [], [error], set()
    while pending:
        cause = pending.pop()
        if not isinstance(cause, BaseException) or id(cause) in seen:
            continue
        seen.add(id(cause))
        causes.append(cause)
        pending.extend([cause.__cause__, cause.__context__, *cause.args])
    # A TLS handshake that does not complete is reported as a read timeout too,
    # but the connection was never established.
    if any(
        isinstance(cause, socket.timeout) and "handshake" in str(cause)
        for cause in causes
    ):
        return False
    # A timeout while reading the reply body surfaces as a ConnectionError.
    return any(
        isinstance(
            cause,
            (requests.exceptions.ReadTimeout, urllib3.exceptions.ReadTimeoutError),
        )
        for cause in causes
    )


def transport_error_message(error: requests.RequestException) -> str:
    """Explain a failed request to the active server without exposing its details."""
    from reana_client.utils import get_api_url

    server = get_api_url()
    if _server_stopped_replying(error):
        return f"REANA server sent no data for {_describe_seconds(REPLY_TIMEOUT)}"
    if isinstance(error, requests.exceptions.JSONDecodeError):
        # The server did answer, but for example with a proxy error page.
        return (
            f"Unexpected response from {server_description(server)}. "
            "The server may be temporarily unavailable."
        )
    return connection_error(server, server, error)


def error_message(error: Exception) -> str:
    """Return an error description that is safe to show for any failure."""
    if isinstance(error, requests.RequestException):
        return transport_error_message(error)
    return str(error)


def exit_on_transport_error(error: requests.RequestException) -> NoReturn:
    """Report a transport failure consistently across commands and exit."""
    display_message(transport_error_message(error), msg_type="error")
    sys.exit(1)


class DifferencesFound(Exception):
    """Raised by a command of :class:`DiffExitStatusCommand` that found differences."""


@contextlib.contextmanager
def _exit_like_diff():
    """Exit with 1 for :class:`DifferencesFound` and with 2 for errors.

    A closed output pipe keeps its exit status, and an interruption exits
    with the status of SIGINT, as neither tells whether there are
    differences.
    """
    try:
        yield
    except DifferencesFound:
        sys.exit(1)
    except KeyboardInterrupt:
        click.echo("Aborted!", err=True)
        sys.exit(INTERRUPTED_EXIT_CODE)
    except SystemExit as error:
        if error.code not in (0, None, BROKEN_PIPE_EXIT_CODE):
            sys.exit(2)
        raise
    except click.exceptions.Exit as error:
        if error.exit_code != 0:
            error.exit_code = 2
        raise
    except click.ClickException as error:
        error.exit_code = 2
        raise


class DiffExitStatusCommand(click.Command):
    """Command that exits like ``diff`` and ``cmp``.

    The command exits with 0 when it finds no differences, with 1 when it
    raises :class:`DifferencesFound`, and with 2 on any error, including the
    errors found while parsing its arguments.
    """

    def make_context(self, *args, **kwargs):
        """Parse the arguments, exiting with 2 on errors."""
        with _exit_like_diff():
            return super().make_context(*args, **kwargs)

    def invoke(self, ctx):
        """Run the command, exiting with 1 for differences and 2 on errors."""
        with _exit_like_diff():
            return super().invoke(ctx)


def check_connection(func):
    """Check if connected to any REANA cluster and report transport failures.

    Commands re-raise ``requests.RequestException`` in front of their generic
    error handling, so that certificate, DNS, refused-connection and timeout
    failures are all explained here, in one place.
    """

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        from reana_client.utils import get_api_url

        try:
            api_url = get_api_url()
        except ValueError as error:
            display_message(str(error), msg_type="error")
            sys.exit(1)
        if not api_url:
            display_message(
                NO_SERVER,
                msg_type="error",
            )
            sys.exit(1)
        try:
            return func(*args, **kwargs)
        except requests.RequestException as error:
            exit_on_transport_error(error)

    return wrapper


def add_workflow_option(func):
    """Add workflow related option to click commands."""

    @click.option(
        "-w",
        "--workflow",
        default=os.environ.get("REANA_WORKON", None),
        callback=workflow_uuid_or_name,
        help="Name or UUID of the workflow. Overrides value of "
        "REANA_WORKON environment variable.",
    )
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def add_pagination_options(func):
    """Add pagination related options to click commands."""

    @click.option(
        "--page",
        default=1,
        type=int,
        help="Results page number (to be used with --size).",
    )
    @click.option(
        "--size",
        type=int,
        help="Size of results per page (to be used with --page).",
    )
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def parse_format_parameters(_format):
    """Return parsed filter parameters."""
    try:
        parsed_filters = []
        filters = " ".join(_format).replace(",", " ")
        for item in shlex.split(filters):
            if "=" in item:
                column_name, _, column_value = item.partition("=")
                filter_item = {
                    "column_name": column_name.lower(),
                    "column_value": column_value,
                }
            else:
                filter_item = {"column_name": item.lower(), "column_value": None}
            parsed_filters.append(filter_item)
        return parsed_filters
    except ValueError as e:
        display_message(
            "Wrong filter format \n{0}".format(e),
            msg_type="error",
        )
        sys.exit(1)


def parse_filter_parameters(filters, filter_names) -> Tuple[List[str], str]:
    """Return parsed filter parameters."""
    try:
        status_filters = []
        search_filters = {}
        filters = list(filters)
        for item in filters:
            if "=" in item:
                filter_name, _, filter_value = item.partition("=")
                filter_name = filter_name.lower()
                if filter_name == "status" and filter_name in filter_names:
                    if filter_value in RUN_STATUSES:
                        status_filters.append(filter_value)
                    else:
                        display_message(
                            "Input status value {} is not valid. ".format(filter_value),
                            msg_type="error",
                        ),
                        sys.exit(1)
                elif filter_name in filter_names:
                    if search_filters.get(filter_name):
                        search_filters[filter_name].append(filter_value)
                    else:
                        search_filters[filter_name] = [filter_value]
                else:
                    display_message(
                        "Filter {} is not valid.".format(filter_name),
                        msg_type="error",
                    ),
                    sys.exit(1)
            else:
                raise click.BadParameter(
                    "Wrong input format. Please use --filter filter_name=filter_value"
                )
        if not search_filters:
            search_filters = None
        else:
            search_filters = json.dumps(search_filters)
        return status_filters, search_filters
    except ValueError as e:
        display_message(
            "Wrong filter format \n{0}".format(e),
            msg_type="error",
        )
        sys.exit(1)


def validate_format_columns(parsed_filters, columns):
    """Exit with an error if a format filter names an unknown column.

    :param parsed_filters: format filters from ``parse_format_parameters``.
    :param columns: the columns that the command can show.
    """
    for filter_ in parsed_filters:
        if filter_["column_name"] not in columns:
            display_message(
                "Format column '{}' is not valid.\n"
                "Available columns are '{}'.".format(
                    filter_["column_name"], "' '".join(sorted(columns))
                ),
                msg_type="error",
            )
            sys.exit(1)


def _cell_matches(cell, expected):
    """Return whether a cell has the value that a format filter expects."""
    if isinstance(cell, list):
        cell = ", ".join(map(str, cell)) if cell else None
    elif isinstance(cell, bool):
        cell = json.dumps(cell)
    return cell is not None and str(cell) == expected


def format_data(parsed_filters, headers, tablib_data):
    """Return the selected columns of the rows that match the format filters.

    Each column is selected once, in the order of its first mention. A column
    missing from the headers is not selected, and a filter on it matches no
    row.

    :returns: the selected rows, as dictionaries, and the selected columns.
    """
    columns = []
    for filter_ in parsed_filters:
        column = filter_["column_name"]
        if column in headers and column not in columns:
            columns.append(column)
    conditions = [
        filter_ for filter_ in parsed_filters if filter_["column_value"] is not None
    ]
    selected_rows = [
        {column: row[column] for column in columns}
        for row in tablib_data.dict
        if all(
            condition["column_name"] in headers
            and _cell_matches(row[condition["column_name"]], condition["column_value"])
            for condition in conditions
        )
    ]
    return selected_rows, columns


def display_formatted_output(
    data: List[List[str]],
    headers: List[str],
    _format: Tuple[str],
    output_format: Optional[str],
    optional_columns: Iterable[str] = (),
) -> None:
    """Format and display output data.

    :param optional_columns: columns that the command shows only when the
        data has them; selecting such a column is valid even when it is
        missing from ``headers``.
    """
    tablib_data = tablib.Dataset()
    tablib_data.headers = headers

    for row in data:
        tablib_data.append(row=row, tags=row)

    parsed_format_filters = parse_format_parameters(_format) if _format else []
    if parsed_format_filters:
        known_columns = list(headers) + [
            column for column in optional_columns if column not in headers
        ]
        validate_format_columns(parsed_format_filters, known_columns)
        rows, columns = format_data(parsed_format_filters, headers, tablib_data)
        if output_format == JSON:
            display_json(rows)
        elif columns:
            rows = [list(row.values()) for row in rows]
            click_table_printer(columns, columns, rows)
    else:
        if output_format == JSON:
            display_json(tablib_data.dict)
        else:
            click_table_printer(headers, [], data)


def format_session_uri(reana_server_url, path, session_secret=None):
    """Format interactive session URI."""
    session_uri = "{reana_server_url}{path}".format(
        reana_server_url=reana_server_url, path=path
    )
    if not session_secret:
        return session_uri
    parsed_uri = urlsplit(session_uri)
    query = parse_qsl(parsed_uri.query, keep_blank_values=True)
    query.append(("token", session_secret))
    return urlunsplit(parsed_uri._replace(query=urlencode(query)))


def get_formatted_progress(progress):
    """Return workflow progress in format of finished/total jobs."""
    total_jobs = progress.get("total", {}).get("total") or "-"
    finished_jobs = progress.get("finished", {}).get("total") or "-"
    return "{0}/{1}".format(finished_jobs, total_jobs)


def key_value_to_dict(ctx, param, value):
    """Convert tuple params to dictionary. e.g `(foo=bar)` to `{'foo': 'bar'}`.

    :param options: A tuple with CLI operational options.
    :returns: A dictionary representation of the given options.
    """
    for op in value:
        if "=" not in op:
            raise click.BadParameter(f'"{op}" must follow format "param=value".')
    return dict(op.split("=", 1) for op in value)


def requires_environments(ctx, param, value):
    """Require passing ``--environments`` flag."""
    if value and not ctx.params.get("environments"):
        raise click.UsageError(
            "`{}` flag requires `--environments` flag.".format(param.opts[0]),
            ctx=ctx,
        )
    return value


class NotRequiredIf(click.Option):
    """Allow only one of two arguments to be missing."""

    def __init__(self, *args, **kwargs):
        """."""
        self.not_required_if = kwargs.pop("not_required_if")
        assert self.not_required_if, "'not_required_if' parameter required"
        super(NotRequiredIf, self).__init__(*args, **kwargs)

    def handle_parse_result(self, ctx, opts, args):
        """Overwritten click method."""
        argument_present = self.name in opts
        other_argument_present = self.not_required_if in opts
        if not argument_present and not other_argument_present:
            raise click.UsageError(
                "At least one of the options: `{}` or `{}` "
                "is required".format(self.name, self.not_required_if),
                ctx=ctx,
            )

        return super(NotRequiredIf, self).handle_parse_result(ctx, opts, args)


# Job details shown in the plain-text logs, in this order.
JOB_LOG_DETAILS = (
    ("compute_backend", "Compute backend"),
    ("backend_job_id", "Job ID"),
    ("docker_img", "Docker image"),
    ("cmd", "Command"),
    ("status", "Status"),
    ("started_at", "Started"),
    ("finished_at", "Finished"),
)


def output_user_friendly_logs(workflow_logs, steps, workflow_id=None):
    """Output workflow logs in a user-friendly manner.

    :param workflow_logs: Dictionary representing the ``logs`` object of the
        logs reply of the REST API.
    :param steps: List of steps to show logs for.
    :param workflow_id: UUID of the workflow, shown with every step.
    """
    # REANA Workflow Engine logs
    if workflow_logs.get("workflow_logs"):
        display_message("Workflow engine logs", msg_type="info", err=False)
        click.echo(workflow_logs["workflow_logs"])

    if workflow_logs.get("engine_specific"):
        click.echo("\n")
        display_message("Engine internal logs", msg_type="info", err=False)
        click.secho(
            json.dumps(workflow_logs["engine_specific"], indent=2, ensure_ascii=False)
        )

    # Service logs (e.g. Dask scheduler/worker pod logs)
    service_logs = workflow_logs.get("service_logs") or {}
    service_names = sorted(
        service_name for service_name, entries in service_logs.items() if entries
    )
    if service_names:
        click.echo("\n")
        display_message("Service logs", msg_type="info", err=False)
        for service_name in service_names:
            entries = service_logs[service_name]
            display_message(f"Service: {service_name}", msg_type="info", err=False)
            for entry in entries:
                component = entry.get("component") or "unknown"
                content = entry.get("content")
                display_detail("Component", component)
                if content:
                    display_detail("Logs")
                    click.secho(content)
                else:
                    # Part of the log report, so keep it on stdout.
                    display_message(
                        f"Component {component} emitted no logs.",
                        msg_type="info",
                        err=False,
                    )

    job_logs = workflow_logs.get("job_logs") or []
    returned_step_names = set(job.get("job_name") for job in job_logs)
    if steps:
        missing_steps = set(steps).difference(returned_step_names)
        if missing_steps:
            display_message(
                "The logs of step(s) {} were not found, "
                "check for spelling mistakes in the step "
                "names.".format(",".join(missing_steps)),
                msg_type="error",
            )
    # Job logs
    if job_logs:
        click.echo("\n")
        display_message("Job logs", msg_type="info", err=False)
    for job in job_logs:
        job_name_or_id = job.get("job_name") or job.get("id")
        display_message(f"Step: {job_name_or_id}", msg_type="info", err=False)
        details = [("Workflow ID", workflow_id, None)] + [
            (
                description,
                job.get(key),
                JOB_STATUS_TO_MSG_COLOR.get(job.get(key)) if key == "status" else None,
            )
            for key, description in JOB_LOG_DETAILS
        ]
        for description, value, colour in details:
            if value:
                display_detail(description, value, value_colour=colour)
        # show actual log content
        if job.get("logs"):
            display_detail("Logs")
            click.secho(job["logs"])
        else:
            # Part of the log report, so keep it on stdout.
            display_message(
                f"Step {job_name_or_id} emitted no logs.",
                msg_type="info",
                err=False,
            )


def retrieve_workflow_logs(
    workflow,
    access_token,
    json_format,
    filters,
    steps,
    chosen_filters,
    available_filters,
    page=None,
    size=None,
):  # noqa: D301
    """Retrieve workflow logs."""
    from reana_client.api.client import get_workflow_logs

    response = get_workflow_logs(
        workflow,
        access_token,
        steps=None if not steps else list(set(steps)),
        page=page,
        size=size,
    )
    workflow_logs = response["logs"]
    if filters:
        workflow_logs["job_logs"] = [
            job
            for job in workflow_logs["job_logs"]
            if all(
                job.get(available_filters[key]) == value
                for key, value in chosen_filters.items()
            )
        ]

    if json_format:
        display_json(response)
        sys.exit(0)

    output_user_friendly_logs(
        workflow_logs,
        None if not steps else list(set(steps)),
        workflow_id=response.get("workflow_id"),
    )


def follow_workflow_logs(
    workflow,
    access_token,
    interval,
    steps,
):  # noqa: D301
    """Continuously poll for workflow or job logs."""
    from reana_client.api.client import get_workflow_logs, get_workflow_status

    if len(steps) > 1:
        display_message(
            "Only one step can be followed at a time, ignoring additional steps.",
            "warning",
        )
    if interval < CLI_LOGS_FOLLOW_MIN_INTERVAL:
        interval = CLI_LOGS_FOLLOW_DEFAULT_INTERVAL
        display_message(
            f"Interval should be an integer greater than or equal to {CLI_LOGS_FOLLOW_MIN_INTERVAL}, resetting to default ({CLI_LOGS_FOLLOW_DEFAULT_INTERVAL} s).",
            "warning",
        )
    step = steps[0] if steps else None

    previous_logs = ""
    previous_job_id = None

    while True:
        response = get_workflow_logs(
            workflow,
            access_token,
            steps=None if not step else [step],
        )
        if response.get("live_logs_enabled", False) is False:
            display_message(
                "Live logs are not enabled. Please rerun the command without the --follow flag.",
                "error",
            )
            sys.exit(1)

        workflow_logs = response["logs"]

        if step:
            # Jobs come in creation order, so the last one is the latest attempt.
            jobs = [job for job in workflow_logs["job_logs"] if job["job_name"] == step]
            if not jobs:
                display_message(
                    f"No job was found for step {step}. Check the step name, "
                    "or try again once the step has started.",
                    "error",
                )
                sys.exit(1)
            job = jobs[-1]
            if job["id"] != previous_job_id:
                previous_logs = ""
                previous_job_id = job["id"]
            logs = job["logs"] or ""
            status = job["status"]
        else:
            logs = workflow_logs["workflow_logs"] or ""
            status = get_workflow_status(workflow, access_token).get("status")

        # Print what the logs gained since the last poll, as it is, or all the
        # logs again if they no longer start with what was printed.
        new_logs = (
            logs[len(previous_logs) :] if logs.startswith(previous_logs) else logs
        )
        if new_logs:
            click.echo(new_logs, nl=False)

        if status in ["finished", "failed", "stopped", "deleted"]:
            subject = "Workflow" if not step else "Job"
            display_message(
                f"{subject} has completed, you might want to rerun the command without the --follow flag.",
                "info",
            )
            return
        previous_logs = logs
        time.sleep(interval)


# Helpers for deleting restarted workflows
def parse_workflow_run_number(
    full_name: str,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Parse a workflow run name into base name, run_number_major and run_number_minor.

    Examples:
        "name.7.1" -> ("name", "7", "1")
        "name.7" -> ("name", "7", None)
        "name.7.1.2" -> ("name", "7", "1.2")
        "name" -> ("name", None, None)
    """
    if not full_name:
        return None, None, None

    parts = str(full_name).split(".")
    i = len(parts) - 1
    while i >= 0 and re.fullmatch(r"\d+", parts[i]):
        i -= 1

    base = ".".join(parts[: i + 1]) if i >= 0 else ""
    numeric = parts[i + 1 :]

    if not base:
        base = None

    if not numeric:
        return base, None, None

    run_number_major = numeric[0]
    run_number_minor = ".".join(numeric[1:]) or None
    return base, run_number_major, run_number_minor


def get_run_number_major_key(full_name: str) -> Optional[str]:
    """
    Return a stable key for grouping restarted runs by run_number_major.

    This returns "<base>.<run_number_major>" so that all restarts/minor runs
    belonging to the same major run can be treated as a single group.

    Examples:
        "helloworld-demo.1" -> "helloworld-demo.1"
        "helloworld-demo.1.1" -> "helloworld-demo.1"
    """
    base, major, _ = parse_workflow_run_number(full_name)
    if not base or not major:
        return None
    return f"{base}.{major}"


def format_run_number_label(full_name: str) -> str:
    """
    Format a user-facing label from a workflow run name.

    Examples:
        "name.7.1" -> "#7.1"
        "name.7" -> "#7"
    """
    _, major, minor = parse_workflow_run_number(full_name)
    if not major:
        return str(full_name)
    return f"#{major}.{minor}" if minor else f"#{major}"


def format_run_label_list(
    labels: Optional[Iterable[str]], max_labels: int = MAX_RUN_LABELS_SHOWN
) -> str:
    """
    Format a list of run labels for compact CLI display.

    Examples:
        ["#7.1", "#7.2"] with max_labels=6 -> "#7.1, #7.2"
        ["#1", "#2", "#3", "#4", "#5", "#6", "#7"] with max_labels=6 -> "#1, #2, #3, #4, #5, #6, +1 more"
    """
    xs = [x for x in (labels or []) if x]
    shown = xs[:max_labels]
    more = len(xs) - len(shown)
    return f"{', '.join(shown)}, +{more} more" if more > 0 else ", ".join(shown)
