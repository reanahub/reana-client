# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2019, 2020, 2021, 2022, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.
"""REANA client workflow related commands."""

import logging
import sys

import click
import requests

from reana_client.cli.utils import (
    add_access_token_options,
    check_connection,
    NotRequiredIf,
)
from reana_client.printer import display_message
from reana_client.utils import parse_secret_from_path, parse_secret_from_literal
from reana_commons.errors import REANASecretAlreadyExists, REANASecretDoesNotExist
from reana_commons.utils import click_table_printer


@click.group(help="Secret management commands")
@click.pass_context
def secrets_group(ctx):
    """Top level wrapper for secrets management."""
    logging.debug(ctx.info_name)


@secrets_group.command()
@click.option(
    "--env",
    multiple=True,
    cls=NotRequiredIf,
    not_required_if="file",
    help="Secrets to be uploaded from literal string. E.g. RUCIO_USERNAME=ruciouser",
)
@click.option(
    "--file",
    multiple=True,
    cls=NotRequiredIf,
    type=click.Path(exists=True, file_okay=True, dir_okay=False, readable=True),
    not_required_if="env",
    help="Secrets to be uploaded from file.",
)
@click.option(
    "--overwrite",
    is_flag=True,
    default=False,
    help="Overwrite the secret if already present",
)
@add_access_token_options
@check_connection
def secrets_add(env, file, overwrite, access_token):  # noqa: D301
    """Add secrets from literal string or from file.

    Examples:\n
    \t $ reana-client secrets-add --env RUCIO_USERNAME=ruciouser\n
    \t $ reana-client secrets-add --file userkey.pem\n
    \t $ reana-client secrets-add --env VOMSPROXY_FILE=x509up_u1000\n
    \t                            --file /tmp/x509up_u1000
    """
    from reana_client.api.client import add_secrets

    secrets_ = {}
    for literal in env:
        if "=" not in literal:
            raise click.BadParameter(
                f'"{literal}" must follow format "SECRET_NAME=VALUE".',
                param_hint="'--env'",
            )
        secret = parse_secret_from_literal(literal)
        secrets_.update(secret)
    for path in file:
        secret = parse_secret_from_path(path)
        secrets_.update(secret)
    try:
        add_secrets(secrets_, overwrite, access_token)
    except REANASecretAlreadyExists as e:
        logging.debug(str(e), exc_info=True)
        display_message(
            "{}No secrets were added. "
            "If you want to overwrite it use --overwrite option.".format(
                "{}\n".format(e) if str(e) else "One of the secrets already exists. "
            ),
            msg_type="error",
        )
        sys.exit(1)
    except requests.RequestException:
        raise
    except Exception as e:
        logging.debug(str(e), exc_info=True)
        display_message(
            "Something went wrong while uploading secrets:\n{}".format(e),
            msg_type="error",
        )
        sys.exit(1)
    else:
        display_message(
            "Secrets {} were successfully uploaded.".format(", ".join(secrets_.keys())),
            msg_type="success",
        )


@secrets_group.command()
@add_access_token_options
@check_connection
@click.argument("secrets", type=str, nargs=-1, required=True)
def secrets_delete(secrets, access_token):  # noqa: D301
    """Delete user secrets by name.

     Examples:\n
    \t $ reana-client secrets-delete RUCIO_USERNAME
    """
    from reana_client.api.client import delete_secrets

    try:
        deleted_secrets = delete_secrets(secrets, access_token)
    except REANASecretDoesNotExist as e:
        logging.debug(str(e), exc_info=True)
        missing_secrets = ", ".join(e.missing_secrets_list)
        display_message(
            f"Secrets {missing_secrets} do not exist. Nothing was deleted",
            msg_type="error",
        )
        sys.exit(1)
    except requests.RequestException:
        raise
    except Exception as e:
        logging.debug(str(e), exc_info=True)
        display_message(
            "Something went wrong while deleting secrets:\n{}".format(e),
            msg_type="error",
        )
        sys.exit(1)
    else:
        display_message(
            "Secrets {} were successfully deleted.".format(", ".join(deleted_secrets)),
            msg_type="success",
        )


@secrets_group.command()
@add_access_token_options
@check_connection
def secrets_list(access_token):  # noqa: D301
    """List user secrets.

    Examples:\n
    \t $ reana-client secrets-list
    """
    from reana_client.api.client import list_secrets

    try:
        secrets = list_secrets(access_token)
        headers = ["name", "type"]
        data = []
        for secret_ in secrets:
            data.append(list(map(str, [secret_["name"], secret_["type"]])))

        click_table_printer(headers, headers, data)
    except requests.RequestException:
        raise
    except Exception as e:
        logging.debug(str(e), exc_info=True)
        display_message(
            "Something went wrong while listing secrets:\n{}".format(e),
            msg_type="error",
        )
        sys.exit(1)
