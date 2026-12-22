# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2019, 2020, 2021, 2024, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.
"""REANA client API utils."""

import re
from email.message import Message

SERVER_MESSAGE_EXCERPT_LENGTH = 200
"""Maximum length of the excerpt shown for an error reply that is not JSON."""


def get_path_from_operation_id(paths_dict, operation_id):
    """Find API path based on operation id."""
    paths = paths_dict.keys()
    for path in paths:
        methods = paths_dict[path].keys()
        for method in methods:
            if paths_dict[path][method]["operationId"] == operation_id:
                return path
    return None


def get_content_disposition_filename(content_disposition_header):
    """Retrieve filename from a Content-Disposition like header.

    Using email module instead of cgi.parse header due to https://peps.python.org/pep-0594/#cgi

    Return a filename if found, otherwise a default string.
    """
    msg = Message()
    msg["content-disposition"] = content_disposition_header
    filename = msg.get_filename()

    return filename if filename else "downloaded_file"


def json_message(response):
    """Return the ``message`` of a JSON reply of the server, if there is one.

    :param response: reply of the server, from Bravado or from requests.
    :return: the message, or ``None`` if the reply has no non-blank one.
    """
    try:
        body = response.json()
    except Exception:
        return None
    if isinstance(body, dict):
        message = body.get("message")
        if isinstance(message, str) and message.strip():
            return message
    return None


def _text_excerpt(response):
    """Return a short excerpt of the text of a reply, without markup."""
    try:
        text = response.text
    except Exception:
        text = None
    if not isinstance(text, str):
        return ""
    # Show text only, without markup, control characters or long lines.
    text = re.sub(r"<[^>]*>", " ", text)
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    if len(text) > SERVER_MESSAGE_EXCERPT_LENGTH:
        text = text[:SERVER_MESSAGE_EXCERPT_LENGTH].rstrip() + "..."
    return text


def server_explanation(response):
    """Return the server's explanation in an error reply, if there is one.

    :param response: reply of the server, from Bravado or from requests.
    :return: the ``message`` of a JSON reply, an excerpt of the text of a
        reply that is not JSON, or ``None``.
    """
    message = json_message(response)
    if message:
        return message
    try:
        response.json()
        return None
    except Exception:
        return _text_excerpt(response) or None


def server_message(response):
    """Return what the server says in an error reply, for the user.

    Clients keep talking to newer servers, which may answer with statuses that
    the bundled OpenAPI specification does not declare, or with replies that
    are not JSON, for example from a proxy. Use the ``message`` of a JSON
    reply, otherwise the status and a short excerpt of the text of the reply.

    :param response: reply of the server, from Bravado or from requests.
    :return: the message to show to the user.
    """
    message = json_message(response)
    if message:
        return message
    status = "{} {}".format(response.status_code, response.reason or "").strip()
    text = _text_excerpt(response)
    return "{}: {}".format(status, text) if text else status
