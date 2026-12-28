# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2018, 2019, 2020, 2021, 2022, 2023, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.
"""CWL v1.0 interface CLI implementation."""

import io
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import traceback
from time import sleep

import click
import requests
import yaml
from bravado.exception import HTTPServerError

from reana_client.cli.utils import add_access_token_options, exit_on_transport_error
from reana_client.config import connection_scope
from reana_client.utils import is_regular_path
from reana_client.version import __version__


def _import_cwltool():
    """Return the ``cwltool`` functions used for dependency discovery.

    ``cwltool`` is an optional dependency installed by the ``cwl-runner``
    extra, so that ``reana-client`` itself does not depend on any workflow
    engine.

    :returns: ``(fetch_document, printdeps)``.
    :raises click.ClickException: if ``cwltool`` cannot be imported.
    """
    try:
        from cwltool.load_tool import fetch_document
        from cwltool.main import printdeps
    except ImportError as error:
        raise click.ClickException(
            "reana-cwl-runner requires cwltool, which could not be imported "
            "({}). Install it with `pip install 'reana-client[cwl-runner]'`. "
            "Running CWL workflows with `reana-client run` does not need "
            "it.".format(error)
        ) from error
    return fetch_document, printdeps


def _require_cwltool(ctx, param, value):
    """Fail early if ``cwltool`` is missing, before any server request."""
    if not ctx.resilient_parsing:
        _import_cwltool()


def findfiles(wo, fn=None):
    """Return a list CWL workflow files."""
    if fn is None:
        fn = []
    if isinstance(wo, dict):
        if wo.get("class") == "File":
            fn.append(wo)
            findfiles(wo.get("secondaryFiles"), fn)
        elif wo.get("class") == "Directory":
            fn.append(wo)
            findfiles(wo.get("secondaryFiles"), fn)
        else:
            for w in wo.values():
                findfiles(w, fn)
    elif isinstance(wo, list):
        for w in wo:
            findfiles(w, fn)
    return fn


def get_file_dependencies_obj(cwl_obj, basedir):
    """Return a dictionary which contains the CWL workflow file dependencies.

    :param cwl_obj: A CWL tool or job which might contain file dependencies.
    :param basedir: Workflow base dir.
    :returns: A dictionary composed of valid CWL file dependencies.
    """
    fetch_document, printdeps = _import_cwltool()
    # Load the document
    # remove filename additions (e.g. 'v1.0/conflict-wf.cwl#collision')
    document = cwl_obj.split("#")[0]
    document_loader, workflow_obj, uri = fetch_document(document)
    in_memory_buffer = io.StringIO()
    # Get dependencies
    printdeps(
        workflow_obj,
        document_loader.loader,
        in_memory_buffer,
        "primary",
        uri,
        basedir=basedir,
    )
    file_dependencies_obj = yaml.safe_load(in_memory_buffer.getvalue())
    in_memory_buffer.close()
    return file_dependencies_obj


def upload_files(files, basedir, workflow_id, access_token):
    """Upload file or directory to REANA server."""
    from reana_client.api.client import upload_file

    for cwl_file_object in files:
        file_path = cwl_file_object.get("location")
        abs_file_path = os.path.join(basedir, file_path)

        if os.path.isdir(abs_file_path):
            for root, dirs, files in os.walk(abs_file_path, topdown=False):
                for next_path in files + dirs:
                    location = os.path.join(root, next_path).replace(basedir + "/", "")
                    upload_files(
                        [{"location": location}],
                        basedir,
                        workflow_id,
                        access_token,
                    )
        else:
            with open(abs_file_path, "r") as f:
                upload_file(workflow_id, f, file_path, access_token)
                logging.error("File {} uploaded.".format(file_path))


def _stage_cwl_member(bundle_dir, basedir, location):
    """Copy one CWL bundle member after enforcing source/destination containment.

    CWL dependency locations are untrusted document input. Absolute paths,
    parent traversal, symlinks (including symlinked parents), missing files, and
    any source outside ``basedir`` are rejected before opening or creating a
    destination. The same normalized relative path is then checked under the
    temporary bundle directory before copying.

    :returns: the normalized bundle-relative path.
    :raises ValueError: if ``location`` is not a safe regular file.
    """
    if not isinstance(location, str) or not location or os.path.isabs(location):
        raise ValueError("Unsafe CWL bundle member path: {!r}".format(location))

    relative_path = os.path.normpath(location)
    if relative_path in (".", "..") or relative_path.startswith(".." + os.sep):
        raise ValueError("CWL bundle member escapes --basedir: {}".format(location))

    basedir = os.path.abspath(basedir)
    source = os.path.abspath(os.path.join(basedir, relative_path))
    if os.path.commonpath([basedir, source]) != basedir:
        raise ValueError("CWL bundle member escapes --basedir: {}".format(location))
    if not is_regular_path(source) or not os.path.isfile(source):
        raise ValueError(
            "CWL bundle member is missing, not regular, or symlinked: {}".format(
                location
            )
        )

    bundle_dir = os.path.abspath(bundle_dir)
    destination = os.path.abspath(os.path.join(bundle_dir, relative_path))
    if os.path.commonpath([bundle_dir, destination]) != bundle_dir:
        raise ValueError("CWL bundle destination escapes staging: {}".format(location))

    os.makedirs(os.path.dirname(destination), exist_ok=True)
    shutil.copyfile(source, destination)
    return relative_path


def _create_cwl_workflow(processfile, jobfile, basedir, access_token):
    """Bundle a CWL workflow and its file dependencies and create it server-side.

    The workflow file (optionally selecting a tool via a ``#fragment``), its CWL
    file dependencies, and the job file are staged into a self-contained bundle
    directory which is uploaded; the server loads and validates it in the
    sandbox, so the CWL spec is never loaded on the client.

    :returns: ``(response, job)`` where ``job`` is the parsed job parameters.
    """
    from reana_client.api.client import create_workflow_from_bundle_dir

    # A '#fragment' on the process file selects a specific tool within it.
    basedir = os.path.abspath(basedir)
    document, _, fragment = processfile.partition("#")
    workflow_rel = os.path.relpath(document, basedir)
    workflow_file = workflow_rel + ("#" + fragment if fragment else "")

    job = {}
    job_rel = None
    if jobfile:
        with open(jobfile) as f:
            job = yaml.safe_load(f)
        job_rel = os.path.relpath(jobfile, basedir)

    cwl_dependencies = findfiles([get_file_dependencies_obj(processfile, basedir)])
    bundle_dir = tempfile.mkdtemp()
    try:
        _stage_cwl_member(bundle_dir, basedir, workflow_rel)
        workflow_dependencies = []
        for dependency in cwl_dependencies:
            dependency_path = _stage_cwl_member(
                bundle_dir, basedir, dependency.get("location")
            )
            if dependency_path != workflow_rel:
                workflow_dependencies.append(dependency_path)
        if job_rel:
            _stage_cwl_member(bundle_dir, basedir, job_rel)

        reana_spec = {"workflow": {"type": "cwl", "file": workflow_file}}
        if workflow_dependencies:
            reana_spec["workflow"]["files"] = sorted(set(workflow_dependencies))
        if job_rel:
            reana_spec["workflow"]["parameters"] = {"file": job_rel}
        with open(os.path.join(bundle_dir, "reana.yaml"), "w") as bundle_yaml:
            yaml.dump(reana_spec, bundle_yaml)

        response = create_workflow_from_bundle_dir(bundle_dir, "cwl-test", access_token)
    finally:
        shutil.rmtree(bundle_dir, ignore_errors=True)
    return response, job


WORKFLOW_ENDED_STATUSES = ("finished", "failed", "stopped", "deleted")
"""Terminal workflow statuses."""

POLLS_AFTER_WORKFLOW_END = 10
"""Number of times to read the engine logs again after the workflow ended."""


ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
"""Colour codes that the engine adds to its log messages."""

ENGINE_FINAL_STATUS = re.compile(
    r"^(?:.* \| (?:INFO|WARNING|ERROR) \| |(?:\[[^]]*\] )?(?:INFO|WARNING|ERROR) )"
    r"Final process status is (\w+)\s*$",
    re.MULTILINE,
)
"""Line in which the CWL engine logs its final process status.

The engine logs a successful status as information and any other status as a
warning, either with its own format or with that of ``cwltool``.
"""


def _engine_final_status(logs):
    """Return the final process status that the CWL engine logged, if any.

    Only whole log lines count, so that the same words in the final output of
    the workflow are not taken for the status.
    """
    statuses = ENGINE_FINAL_STATUS.findall(ANSI_ESCAPE.sub("", logs))
    return statuses[-1] if statuses else None


FINAL_OUTPUT_MARKER = "FinalOutput"
"""Marker that the CWL engine writes before and after the final output."""

FINAL_OUTPUT_LINE = re.compile(r"(?:[^|]* \| [^|]* \| [^|]* \| INFO \| )?FinalOutput")
"""Start of the log line in which the CWL engine logs the final output.

The engine logs this line both bare and with its timestamped format.
"""


def _extract_final_output(logs):
    """Return the final output that the CWL engine logged last, if any.

    The engine logs the output as JSON between two markers, on a line of its
    own. Only such whole lines count, and decoding the JSON finds its end, so
    that markers in the logged workflow parameters or inside the output, for
    example in a file name, are not taken for those of the output.
    """
    decoder = json.JSONDecoder()
    final_output = None
    for line in ANSI_ESCAPE.sub("", logs).split("\n"):
        start = FINAL_OUTPUT_LINE.match(line)
        if not start:
            continue
        try:
            _, end = decoder.raw_decode(line, start.end())
        except ValueError:
            continue
        if line[end:].rstrip() == FINAL_OUTPUT_MARKER:
            final_output = line[start.end() : end]
    return final_output


def _final_output(status, logs):
    """Return the final output of a CWL workflow, or log why there is none.

    :param status: the last status of the workflow.
    :param logs: the engine logs of the workflow.
    :returns: the final output as a JSON string, or ``None`` if the workflow
        did not succeed or its final output is missing.
    """
    if status in ("failed", "stopped", "deleted"):
        logging.error(f"Workflow execution failed (workflow status: {status}).")
        return None
    final_status = _engine_final_status(logs)
    if final_status not in (None, "success"):
        logging.error(
            f"Workflow execution failed (final process status: {final_status})."
        )
        return None
    final_output = _extract_final_output(logs)
    if final_output is None:
        if status == "finished":
            logging.error(
                "The workflow finished, but its CWL output could not be retrieved."
            )
        else:
            logging.error("Workflow execution failed")
        return None
    return final_output


class CWLRunnerCommand(click.Command):
    """Command that keeps one server and one saved login for its whole run."""

    def main(self, *args, **kwargs):
        """Enter the scope before Click resolves the access token option."""
        with connection_scope():
            return super().main(*args, **kwargs)


@click.command(cls=CWLRunnerCommand)
@click.version_option(version=__version__)
@click.option("--quiet", is_flag=True, help="No diagnostic output")
@click.option(
    "--outdir",
    type=click.Path(),
    help="Output directory, defaults to the current directory",
)
@click.option("--basedir", type=click.Path(), help="Base directory.")
# Declared before the access token option, whose callback may use or refresh a
# stored login over the network. Click runs the callbacks of options missing
# from the command line in declaration order, and an access token given on the
# command line needs no network access, so a missing cwltool is reported before
# contacting any server. The eager --help and --version options still win.
@click.option(
    "--require-cwltool",
    is_flag=True,
    expose_value=False,
    hidden=True,
    callback=_require_cwltool,
)
@add_access_token_options
@click.argument("processfile")
@click.argument("jobfile", required=False)
@click.pass_context
def cwl_runner(ctx, quiet, outdir, basedir, processfile, jobfile, access_token):
    """Run CWL files in a standard format <workflow.cwl> <job.json>."""
    from reana_client.utils import get_api_url
    from reana_client.api.client import (
        get_workflow_logs,
        get_workflow_status,
        start_workflow,
    )

    logging.basicConfig(
        format="[%(levelname)s] %(message)s",
        stream=sys.stderr,
        level=logging.INFO if quiet else logging.DEBUG,
    )
    try:
        basedir = basedir or os.path.abspath(os.path.dirname(processfile))
        logging.info("Connecting to {0}".format(get_api_url()))

        response, job = _create_cwl_workflow(
            processfile, jobfile, basedir, access_token
        )

        logging.error(response)
        workflow_name = response["workflow_name"]
        workflow_id = response["workflow_id"]
        logging.info(
            "Workflow {0}/{1} has been created.".format(workflow_name, workflow_id)
        )
        file_dependencies_list = []
        for cwlobj in [processfile, jobfile]:
            if not cwlobj:
                continue
            file_dependencies_obj = get_file_dependencies_obj(cwlobj, basedir)
            file_dependencies_list.append(file_dependencies_obj)
        files_to_upload = findfiles(file_dependencies_list)
        upload_files(files_to_upload, basedir, workflow_id, access_token)
        response = start_workflow(workflow_id, access_token, job)
        logging.error(response)

        first_logs = ""
        polls_after_end = 0
        while True:
            sleep(1)
            logging.error("Polling workflow logs")
            status = get_workflow_status(workflow_id, access_token).get("status")
            # Only the engine logs are needed; the job logs are paginated.
            response = get_workflow_logs(workflow_id, access_token, size=1)
            logs = response["logs"]["workflow_logs"] or ""
            if logs != first_logs:
                logging.error(logs[len(first_logs) :])
                first_logs = logs

            if (
                _engine_final_status(logs)
                or "Traceback (most recent call last)" in logs
            ):
                break
            if status in WORKFLOW_ENDED_STATUSES:
                # The workflow controller stores the engine logs shortly after
                # the status, so keep reading them for a little while.
                if polls_after_end == POLLS_AFTER_WORKFLOW_END:
                    break
                polls_after_end += 1

        json_output = _final_output(status, logs)
        if json_output is None:
            sys.exit(1)
        sys.stdout.write(json_output)
        sys.stdout.write("\n")
        sys.stdout.flush()

    except requests.RequestException as e:
        exit_on_transport_error(e)
    except HTTPServerError as e:
        logging.error(traceback.print_exc())
        logging.error(e)
    except Exception:
        logging.error(traceback.print_exc())


if __name__ == "__main__":
    cwl_runner()
