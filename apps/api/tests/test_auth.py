"""Token verification with locally generated keys: no network, no database."""

import json
import time
from collections.abc import Iterator
from typing import Annotated, Any
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Depends
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm

from core.auth import Claims, InvalidTokenError, TokenVerifier, current_user, get_verifier
from core.db import get_user_db
from main import app

ISSUER = "http://auth.test/auth/v1"


def _key(kid: str) -> tuple[ec.EllipticCurvePrivateKey, dict[str, Any]]:
    private = ec.generate_private_key(ec.SECP256R1())
    jwk = ECAlgorithm.to_jwk(private.public_key(), as_dict=True)
    jwk.update({"kid": kid, "alg": "ES256", "use": "sig"})
    return private, jwk


class FakeJWKS(jwt.PyJWKClient):
    """Serves key sets from memory; each fetch returns the next set (to simulate rotation)."""

    def __init__(self, *key_sets: list[dict[str, Any]]) -> None:
        super().__init__("http://auth.test/jwks", cache_jwk_set=True, lifespan=600)
        self._sets = list(key_sets)
        self.fetches = 0

    def fetch_data(self) -> Any:
        data = {"keys": self._sets[min(self.fetches, len(self._sets) - 1)]}
        self.fetches += 1
        # Same bookkeeping as the real client: each fetch starts the refetch cooldown.
        self._last_successful_fetch = time.monotonic()
        return data

    def let_cooldown_pass(self) -> None:
        assert self._last_successful_fetch is not None
        self._last_successful_fetch -= self.cooldown_duration + 1


PRIVATE, JWK = _key("key-1")


def _claims(**overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    base = {
        "sub": str(uuid4()),
        "aud": "authenticated",
        "iss": ISSUER,
        "iat": now,
        "exp": now + 3600,
        "role": "authenticated",
        "email": "maya@demo.test",
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def _token(
    claims: dict[str, Any], key: Any = PRIVATE, kid: str = "key-1", alg: str = "ES256"
) -> str:
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


def _verifier(*key_sets: list[dict[str, Any]]) -> TokenVerifier:
    return TokenVerifier(FakeJWKS(*(key_sets or ([JWK],))), ISSUER)


def test_valid_token_returns_claims() -> None:
    claims = _claims()
    result = _verifier().verify(_token(claims))
    assert str(result.user_id) == claims["sub"]
    assert result.email == "maya@demo.test"
    assert result.raw["role"] == "authenticated"


@pytest.mark.parametrize(
    ("label", "claims"),
    [
        ("expired", _claims(exp=int(time.time()) - 120)),
        ("wrong issuer", _claims(iss="http://evil.test/auth/v1")),
        ("wrong audience", _claims(aud="someone-else")),
        ("service role token", _claims(role="service_role")),
        ("anon token", _claims(role="anon")),
        ("subject not a user id", _claims(sub="not-a-uuid")),
        ("missing exp", _claims(exp=None)),
        ("missing sub", _claims(sub=None)),
    ],
)
def test_rejected_claims(label: str, claims: dict[str, Any]) -> None:
    with pytest.raises(InvalidTokenError):
        _verifier().verify(_token(claims))


def test_tampered_payload_is_rejected() -> None:
    header, _, signature = _token(_claims()).split(".")
    forged_payload = jwt.utils.base64url_encode(
        json.dumps(_claims(sub=str(uuid4()))).encode()
    ).decode()
    with pytest.raises(InvalidTokenError):
        _verifier().verify(f"{header}.{forged_payload}.{signature}")


def test_hs256_shared_secret_token_is_refused() -> None:
    token = jwt.encode(
        _claims(), "super-secret-jwt-token-with-at-least-32-characters-long", "HS256"
    )
    with pytest.raises(InvalidTokenError):
        _verifier().verify(token)


def test_unsigned_token_is_refused() -> None:
    token = jwt.encode(_claims(), key="", algorithm="none")
    with pytest.raises(InvalidTokenError):
        _verifier().verify(token)


def test_token_from_an_unknown_key_is_refused() -> None:
    other_private, _ = _key("attacker")
    client = FakeJWKS([JWK])
    verifier = TokenVerifier(client, ISSUER)
    forged = _token(_claims(), key=other_private, kid="attacker")
    with pytest.raises(InvalidTokenError):
        verifier.verify(forged)
    assert client.fetches == 1, "inside the cooldown an unknown kid must not trigger a refetch"
    client.let_cooldown_pass()
    with pytest.raises(InvalidTokenError):
        verifier.verify(forged)
    assert client.fetches == 2, "after the cooldown an unknown kid triggers one refetch"


def test_rotated_key_is_picked_up_after_the_cooldown() -> None:
    new_private, new_jwk = _key("key-2")
    client = FakeJWKS([JWK], [JWK, new_jwk])
    verifier = TokenVerifier(client, ISSUER)
    verifier.verify(_token(_claims()))  # caches the old key set
    client.let_cooldown_pass()
    result = verifier.verify(_token(_claims(), key=new_private, kid="key-2"))
    assert isinstance(result, Claims)
    assert client.fetches == 2


def test_garbage_is_rejected() -> None:
    with pytest.raises(InvalidTokenError):
        _verifier().verify("not.a.jwt")


# ---- Routes, with the verifier swapped for the fake one and no database ----


@pytest.fixture
def client() -> Iterator[TestClient]:
    verifier = _verifier()
    app.dependency_overrides[get_verifier] = lambda: verifier

    # Keeps the real auth dependency: routes get their login check through get_user_db.
    def no_db(_: Annotated[Claims, Depends(current_user)]) -> Iterator[object]:
        yield object()

    app.dependency_overrides[get_user_db] = no_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_health_needs_no_login(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/me", "/accounts", f"/accounts/{uuid4()}"])
def test_routes_need_a_token(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer nonsense"}).status_code == 401
    expired = _token(_claims(exp=int(time.time()) - 120))
    assert client.get(path, headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_validation_errors_do_not_echo_input(client: TestClient) -> None:
    secret_looking = "merchant-and-amount-23.40"
    r = client.get(
        f"/accounts/{secret_looking}", headers={"Authorization": f"Bearer {_token(_claims())}"}
    )
    assert r.status_code == 422
    assert secret_looking not in r.text
