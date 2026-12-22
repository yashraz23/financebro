"""Login-token verification (SPEC §6 Access; docs/DECISIONS.md D-005, D-006).

The browser logs in with Supabase and sends its access token as `Authorization: Bearer <jwt>`.
Tokens must be signed with an asymmetric key from the project's JWKS (ES256 or RS256). The legacy
shared-secret HS256 is refused. Keys are cached for 10 minutes and refetched when a token names a
key id we haven't seen (Supabase rotates keys; the local CLI can regenerate them).
"""

from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from core.config import get_settings

ALLOWED_ALGORITHMS = ["ES256", "RS256"]
REQUIRED_CLAIMS = ["exp", "iat", "sub", "aud", "iss"]
AUDIENCE = "authenticated"


class InvalidTokenError(Exception):
    """The token is missing, malformed, expired, or not signed by our auth server."""


@dataclass(frozen=True)
class Claims:
    """A verified login. `raw` is passed to Postgres so auth.uid() works inside RLS policies."""

    user_id: UUID
    email: str | None
    raw: dict[str, Any]


class TokenVerifier:
    def __init__(self, jwks_client: jwt.PyJWKClient, issuer: str) -> None:
        self._jwks = jwks_client
        self._issuer = issuer

    def verify(self, token: str) -> Claims:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") not in ALLOWED_ALGORITHMS:
                raise InvalidTokenError("unsupported signing algorithm")
            # Refetches the key set if the token's kid is unknown.
            key = self._jwks.get_signing_key_from_jwt(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                key.key,
                algorithms=ALLOWED_ALGORITHMS,
                audience=AUDIENCE,
                issuer=self._issuer,
                options={"require": REQUIRED_CLAIMS},
                leeway=30,
            )
        except InvalidTokenError:
            raise
        except (jwt.PyJWTError, jwt.PyJWKClientError, ValueError) as exc:
            raise InvalidTokenError(type(exc).__name__) from None

        if claims.get("role") != AUDIENCE:
            raise InvalidTokenError("not a signed-in user token")
        try:
            user_id = UUID(str(claims["sub"]))
        except ValueError:
            raise InvalidTokenError("subject is not a user id") from None
        email = claims.get("email")
        return Claims(user_id=user_id, email=email if isinstance(email, str) else None, raw=claims)


@lru_cache
def get_verifier() -> TokenVerifier:
    settings = get_settings()
    client = jwt.PyJWKClient(settings.jwks_url, cache_jwk_set=True, lifespan=600, timeout=5)
    return TokenVerifier(client, settings.auth_issuer)


_bearer = HTTPBearer(auto_error=False)


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    verifier: Annotated[TokenVerifier, Depends(get_verifier)],
) -> Claims:
    """FastAPI dependency: the verified caller, or 401."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Sign in first.", {"WWW-Authenticate": "Bearer"}
        )
    try:
        return verifier.verify(credentials.credentials)
    except InvalidTokenError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Your session has expired or is invalid. Sign in again.",
            {"WWW-Authenticate": "Bearer"},
        ) from None
