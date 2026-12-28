"""Encryption and keyed hashes for stored credentials (SPEC §9: encrypt calendar links and any
connection tokens; DECISIONS D-020).

- Ciphertext format: "v1.<kid>.<base64url(nonce || ciphertext || tag)>", AES-256-GCM with a fresh
  12-byte random nonce every time. The associated data binds it to its place
  ("calendar_sources.url_enc.<user_id>"), so a value copied into another user's row won't decrypt.
- Keys come from SECRETS_KEYS ("kid:base64key,..."): the first encrypts, every listed key decrypts
  (rotation: add a new key first, re-encrypt, then drop the old one).
- Each purpose gets its own subkey (HKDF-SHA256), so encrypting and hashing never share a key.
- With no keys configured, everything here raises CryptoUnavailable: features that store
  credentials refuse rather than fall back to a known key.
"""

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass
from functools import lru_cache

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from core.config import get_settings

VERSION = "v1"


class CryptoUnavailable(RuntimeError):
    """No encryption keys are configured."""


class DecryptFailed(ValueError):
    """The value can't be decrypted with any configured key (wrong place, changed key, damage)."""


@dataclass(frozen=True)
class Keyring:
    keys: tuple[tuple[str, bytes], ...]  # (kid, 32-byte key), the first encrypts

    @property
    def current(self) -> tuple[str, bytes]:
        return self.keys[0]

    def get(self, kid: str) -> bytes | None:
        return next((k for i, k in self.keys if i == kid), None)


def parse_keys(spec: str) -> Keyring:
    keys: list[tuple[str, bytes]] = []
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        kid, sep, b64 = part.partition(":")
        if not sep or not kid.isalnum() or len(kid) > 16:
            raise ValueError("SECRETS_KEYS entries look like kid:base64key")
        key = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4))
        if len(key) != 32:
            raise ValueError("each SECRETS_KEYS key must be 32 bytes")
        keys.append((kid, key))
    if not keys:
        raise CryptoUnavailable("no SECRETS_KEYS configured")
    return Keyring(tuple(keys))


@lru_cache
def keyring() -> Keyring:
    return parse_keys(get_settings().secrets_keys)


def available() -> bool:
    try:
        keyring()
    except (CryptoUnavailable, ValueError):
        return False
    return True


def _subkey(key: bytes, purpose: str) -> bytes:
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=purpose.encode())
    return hkdf.derive(key)


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def encrypt(plaintext: str, place: str) -> str:
    """`place` names where the value lives, including the owner: "table.column.<user_id>"."""
    kid, key = keyring().current
    nonce = os.urandom(12)
    sealed = AESGCM(_subkey(key, "encrypt")).encrypt(nonce, plaintext.encode(), place.encode())
    return f"{VERSION}.{kid}.{_b64e(nonce + sealed)}"


def decrypt(token: str, place: str) -> str:
    try:
        version, kid, body = token.split(".", 2)
        key = keyring().get(kid)
        if version != VERSION or key is None:
            raise DecryptFailed("unknown key")
        raw = _b64d(body)
        plain = AESGCM(_subkey(key, "encrypt")).decrypt(raw[:12], raw[12:], place.encode())
    except CryptoUnavailable:
        raise
    except Exception:
        raise DecryptFailed("can't decrypt") from None
    return plain.decode()


def keyed_hash(value: str, purpose: str) -> bytes:
    """A stable HMAC-SHA256 under the current key's subkey for `purpose` (e.g. "push-endpoint",
    "event-fp"): equal inputs match without storing the input."""
    _, key = keyring().current
    return hmac.new(_subkey(key, purpose), value.encode(), hashlib.sha256).digest()


def keyed_hashes(value: str, purpose: str) -> list[bytes]:
    """`keyed_hash` under every key in the ring, the current one first: lookups still find rows
    hashed before a key rotation."""
    return [
        hmac.new(_subkey(key, purpose), value.encode(), hashlib.sha256).digest()
        for _, key in keyring().keys
    ]
