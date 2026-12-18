"""Who is calling, so each person's repository list is theirs alone.

In order of precedence:

1. **A signed-in account**: Google (or an emailed link) through Neon Auth, sent as `Authorization: Bearer <JWT>` and
   verified against Neon's public keys (`appcore.accounts`). The same list on every device. Off unless
   NEON_AUTH_BASE_URL is set.
2. **A browser**: a random token the browser makes once and sends as `X-Visitor`. Anonymous, private to that browser.

Only hashes are used as ids; tokens, JWTs and user ids are never stored. Nothing in a request body can choose who
you are. The hashes match the portfolio site's, so the same browser or account owns the same repositories on both.
"""

from __future__ import annotations

import hashlib
import re
from typing import Annotated

from fastapi import Header, HTTPException, Request

from appcore.accounts import SignInError

VISITOR = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
OWNER = "owner"  # repositories indexed before identities existed belong to the site owner


def _hash(kind: bytes, value: str) -> str:
    return hashlib.sha256(kind + b"|" + value.encode()).hexdigest()[:40]


def account(request: Request, authorization: str | None) -> str | None:
    """The signed-in account's id ("u:…"), None when not signed in; 401 for a token that doesn't verify."""
    accounts = getattr(request.app.state, "accounts", None)
    if not accounts or not authorization or not authorization.lower().startswith("bearer "):
        return None
    try:
        return "u:" + _hash(b"site-user", accounts.user_id(authorization[7:].strip()))
    except SignInError:
        raise HTTPException(401, "Your sign-in has expired. Sign in again.") from None


def browser(token: str | None) -> str | None:
    return "b:" + _hash(b"site-visitor", token) if token and VISITOR.match(token) else None


def tenant(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_visitor: Annotated[str | None, Header()] = None,
) -> str:
    """Whose data this request reads and writes."""
    if who := account(request, authorization) or browser(x_visitor):
        return who
    raise HTTPException(401, "Missing visitor identity: reload the page.")
