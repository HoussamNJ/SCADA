"""Key management and symmetric cryptography.

* A single master key (KEK) never leaves this module.
* Purpose-bound sub-keys are derived with HKDF-SHA256 (key separation: a key used
  to encrypt templates is never used to sign JWTs or chain audit logs).
* Templates / secrets are encrypted with AES-256-GCM; the AAD binds a ciphertext
  to its owner and modality so it cannot be swapped onto another identity.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import threading
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import settings

logger = logging.getLogger("bioauth.crypto")

CURRENT_KEY_ID = "k1"
_HKDF_SALT = b"scada-bioauth/v1"


@dataclass(frozen=True)
class Sealed:
    key_id: str
    nonce: bytes
    ciphertext: bytes


class KeyManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._master: bytes | None = None
        self._cache: dict[tuple[str, str], bytes] = {}

    # -- master key -------------------------------------------------------------
    def _load_master(self) -> bytes:
        if settings.MASTER_KEY_B64:
            key = base64.b64decode(settings.MASTER_KEY_B64)
        else:
            path = settings.MASTER_KEY_FILE
            if path.exists():
                key = base64.b64decode(path.read_text().strip())
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                key = secrets.token_bytes(32)
                path.write_text(base64.b64encode(key).decode())
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
                logger.warning("Generated new master key at %s (protect / back up this file).", path)
        if len(key) != 32:
            raise RuntimeError("Master key must be 32 bytes (AES-256).")
        return key

    def _master_key(self) -> bytes:
        with self._lock:
            if self._master is None:
                self._master = self._load_master()
            return self._master

    def reset(self) -> None:  # used by tests
        with self._lock:
            self._master = None
            self._cache.clear()

    # -- derivation ---------------------------------------------------------------
    def derive(self, purpose: str, key_id: str = CURRENT_KEY_ID) -> bytes:
        k = (purpose, key_id)
        if k not in self._cache:
            hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=_HKDF_SALT,
                        info=f"{purpose}:{key_id}".encode())
            self._cache[k] = hkdf.derive(self._master_key())
        return self._cache[k]

    # -- AEAD ---------------------------------------------------------------------
    def seal(self, plaintext: bytes, aad: bytes, purpose: str) -> Sealed:
        nonce = secrets.token_bytes(12)
        ct = AESGCM(self.derive(purpose)).encrypt(nonce, plaintext, aad)
        return Sealed(CURRENT_KEY_ID, nonce, ct)

    def open(self, sealed: Sealed, aad: bytes, purpose: str) -> bytes:
        # raises cryptography.exceptions.InvalidTag on tampering / wrong owner
        return AESGCM(self.derive(purpose, sealed.key_id)).decrypt(sealed.nonce, sealed.ciphertext, aad)

    # -- MAC ----------------------------------------------------------------------
    def mac(self, purpose: str, data: bytes) -> str:
        return hmac.new(self.derive(purpose), data, hashlib.sha256).hexdigest()


keys = KeyManager()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def wipe(buf: bytearray | None) -> None:
    """Best-effort zeroisation of a mutable buffer holding raw biometric data."""
    if buf is not None:
        for i in range(len(buf)):
            buf[i] = 0
