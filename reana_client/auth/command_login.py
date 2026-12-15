# -*- coding: utf-8 -*-
#
# This file is part of REANA.
# Copyright (C) 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.
"""Keep the saved login usable for as long as a command is running."""

from datetime import timedelta
from typing import Callable, Tuple

from reana_client.auth import oidc
from reana_client.config import invocation_state

MAX_CHECK_INTERVAL = timedelta(seconds=oidc.EXPIRY_LEEWAY_SECONDS / 2)
"""Longest time for which a command uses its access token without a check.

A checked token lives at least for the expiry leeway, so this must be shorter.
"""


def _account(access_token: str) -> Tuple:
    """Return the claims by which REANA identifies the user of a token."""
    claims = oidc.decode_jwt_claims(access_token)
    return claims.get("iss"), claims.get("sub")


class _CommandLogin:
    """Access token of the saved login, as used by one running command."""

    def __init__(self, access_token: str, on_error: Callable[[Exception], None]):
        self.initial_token = access_token
        self.on_error = on_error
        self._use(access_token)

    def _use(self, access_token: str) -> None:
        """Use a token without a check for at most half of its lifetime.

        Checking before every request would refresh over and over the tokens
        that live for less time than the expiry leeway. Such tokens are always
        new here, so their whole lifetime is still ahead. Both claims come from
        the clock of the issuer, which may differ from the local one, so use
        the local time only if the token does not tell when it was issued.
        """
        self.access_token = access_token
        self.checked_at = oidc.utcnow()
        self.check_after = MAX_CHECK_INTERVAL
        claims = oidc.decode_jwt_claims(access_token)
        try:
            issued_at = claims.get("iat", self.checked_at.timestamp())
            lifetime = timedelta(seconds=claims["exp"] - issued_at)
        except (KeyError, TypeError, ValueError, OverflowError):
            return
        self.check_after = min(MAX_CHECK_INTERVAL, lifetime / 2)

    @staticmethod
    def _renew(clock_set_back: bool) -> str:
        """Return a valid token of the saved login, refreshing it when needed."""
        if clock_set_back:
            # The saved expiry was calculated before the change of the clock.
            server_url = oidc.get_active_server()
            return oidc.refresh_credentials(server_url)["access_token"]
        return oidc.get_access_token()

    def current_token(self) -> str:
        """Return a valid token, refreshing the saved login when needed."""
        elapsed = oidc.utcnow() - self.checked_at
        clock_set_back = elapsed < timedelta(0)
        if not clock_set_back and elapsed < self.check_after:
            return self.access_token
        try:
            access_token = self._renew(clock_set_back)
            if _account(access_token) != _account(self.initial_token):
                raise oidc.AuthenticationError(
                    "The saved login was changed to another account, so this "
                    "command was stopped. Run it again to use the new account."
                )
        except Exception as error:
            self.on_error(error)
            raise
        self._use(access_token)
        return access_token


def remember_login(access_token: str, on_error: Callable[[Exception], None]) -> None:
    """Remember that the running command uses the saved login.

    :param access_token: access token that the command passes to the API client.
    :param on_error: called when the login can no longer be used; expected to
        stop the command.
    """
    invocation_state()["login"] = _CommandLogin(access_token, on_error)


def current_access_token(access_token: str) -> str:
    """Return the access token to use for the next request.

    The token of the saved login may expire while a command is still running.
    Any other token is returned unchanged, such as an explicit token or a token
    passed by users of the Python API.
    """
    login = invocation_state().get("login")
    if login and access_token == login.initial_token:
        return login.current_token()
    return access_token
