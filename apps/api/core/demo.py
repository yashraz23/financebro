"""Demo visitors: anonymous logins with a private copy of a made-up person (DECISIONS D-025).

They can use the app, but nothing that reaches outside it: no uploads (a stranger's real
screenshot), invites, email, push or calendar links. Checked on the verified token, which the
visitor can't change.
"""

from typing import Annotated

from fastapi import Depends, HTTPException

from core.auth import Claims, current_user

MESSAGE = "That's switched off in the demo. Create a free account to use it."


def is_demo_visitor(claims: Claims) -> bool:
    return claims.raw.get("is_anonymous") is True


def real_account(claims: Annotated[Claims, Depends(current_user)]) -> Claims:
    if is_demo_visitor(claims):
        raise HTTPException(403, MESSAGE)
    return claims
