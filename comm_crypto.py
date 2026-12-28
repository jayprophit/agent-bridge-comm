# SPDX-License-Identifier: AGPL-3.0-or-later
"""Optional vetted authenticated encryption provider (ABC-S005).

Uses the `cryptography` package (AES-256-GCM / ChaCha20-Poly1305). No homemade
cryptography. Fails closed when the provider is unavailable or a key is
missing/revoked. Keys are supplied from external storage (environment/keyring),
never persisted in the message database.
"""
from __future__ import annotations

import base64
import os
from typing import Any

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
    CRYPTO_AVAILABLE = True
except Exception:  # ImportError or platform issue
    AESGCM = None
    ChaCha20Poly1305 = None
    CRYPTO_AVAILABLE = False

ALGORITHMS = ("AES-256-GCM", "ChaCha20-Poly1305")
NONCE_BYTES = 12
KEY_BYTES = 32


class CryptoUnavailable(RuntimeError):
    pass


class CryptoError(ValueError):
    pass


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: Any) -> bytes:
    if not isinstance(text, str):
        raise CryptoError("base64 field required")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except Exception as e:
        raise CryptoError("bad base64: " + str(e)[:40])


class CryptoProvider:
    def __init__(self, keys: dict[str, bytes], active_key_id: str | None = None,
                 require_available: bool = True):
        if not CRYPTO_AVAILABLE:
            if require_available:
                raise CryptoUnavailable("cryptography package unavailable; refusing to downgrade encryption")
        self._keys: dict[str, bytes] = {}
        self._revoked: set[str] = set()
        for kid, key in (keys or {}).items():
            self.add_key(kid, key)
        self.active_key_id = active_key_id or next(iter(self._keys), None)
        if self.active_key_id is not None and self.active_key_id not in self._keys:
            raise CryptoError("unknown active_key_id")

    def _require(self) -> None:
        if not CRYPTO_AVAILABLE:
            raise CryptoUnavailable("cryptography package unavailable")

    def add_key(self, key_id: str, key: bytes) -> None:
        self._require()
        if not isinstance(key_id, str) or not key_id or len(key_id) > 100:
            raise CryptoError("invalid key_id")
        if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_BYTES:
            raise CryptoError("key must be 32 bytes")
        self._keys[key_id] = bytes(key)
        self._revoked.discard(key_id)

    def rotate_key(self, key_id: str, key: bytes) -> None:
        self.add_key(key_id, key)
        self.active_key_id = key_id

    def revoke_key(self, key_id: str) -> None:
        if key_id not in self._keys:
            raise CryptoError("unknown key")
        self._revoked.add(key_id)
        if self.active_key_id == key_id:
            self.active_key_id = None

    def encrypt(self, plaintext: bytes, *, aad: bytes = b"",
                algorithm: str = "AES-256-GCM", key_id: str | None = None) -> dict[str, Any]:
        self._require()
        kid = key_id or self.active_key_id
        if not kid or kid not in self._keys or kid in self._revoked:
            raise CryptoError("no active usable key")
        if algorithm not in ALGORITHMS:
            raise CryptoError("unsupported algorithm")
        if not isinstance(plaintext, (bytes, bytearray)):
            raise CryptoError("plaintext must be bytes")
        nonce = os.urandom(NONCE_BYTES)
        key = self._keys[kid]
        try:
            if algorithm == "AES-256-GCM":
                ct = AESGCM(key).encrypt(nonce, bytes(plaintext), aad)
            else:
                ct = ChaCha20Poly1305(key).encrypt(nonce, bytes(plaintext), aad)
        except Exception as e:
            raise CryptoError("encryption failed: " + str(e)[:60])
        return {"v": 1, "alg": algorithm, "key_id": kid, "nonce": _b64(nonce),
                "ciphertext": _b64(ct)}

    def decrypt(self, envelope: dict[str, Any], *, aad: bytes = b"") -> bytes:
        self._require()
        if not isinstance(envelope, dict) or envelope.get("v") != 1:
            raise CryptoError("unsupported envelope")
        alg = envelope.get("alg")
        kid = envelope.get("key_id")
        if alg not in ALGORITHMS:
            raise CryptoError("unsupported algorithm")
        if not isinstance(kid, str) or kid not in self._keys or kid in self._revoked:
            raise CryptoError("key unavailable or revoked")
        nonce = _unb64(envelope.get("nonce"))
        ct = _unb64(envelope.get("ciphertext"))
        if len(nonce) != NONCE_BYTES:
            raise CryptoError("bad nonce length")
        key = self._keys[kid]
        try:
            if alg == "AES-256-GCM":
                return AESGCM(key).decrypt(nonce, ct, aad)
            return ChaCha20Poly1305(key).decrypt(nonce, ct, aad)
        except Exception:
            raise CryptoError("authentication failed (tampered or wrong key/aad)")
