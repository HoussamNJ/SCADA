"""TOTP (RFC 6238) - the non-biometric alternative / degraded-mode authenticator.

The shared secret is stored AES-GCM encrypted (purpose 'totp-secret').
"""
import io
import time

import pyotp
import segno

from app.security.crypto import Sealed, keys

ISSUER = "SCADA-BioAuth"


def new_secret() -> str:
    return pyotp.random_base32()


def seal_secret(secret: str, user_id: int) -> bytes:
    s = keys.seal(secret.encode(), f"totp|{user_id}".encode(), "totp-secret")
    return s.key_id.encode() + b"." + s.nonce + s.ciphertext


def open_secret(blob: bytes, user_id: int) -> str:
    key_id, rest = blob.split(b".", 1)
    sealed = Sealed(key_id.decode(), rest[:12], rest[12:])
    return keys.open(sealed, f"totp|{user_id}".encode(), "totp-secret").decode()


def provisioning(secret: str, username: str) -> dict:
    uri = pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=ISSUER)
    buf = io.BytesIO()
    segno.make(uri, micro=False).save(buf, kind="svg", scale=4, dark="#0b1220", light="#ffffff", xmldecl=False)
    return {"otpauth_uri": uri, "secret": secret,
            "qr_svg": buf.getvalue().decode()}


def verify(secret: str, code: str, last_used_step: int | None) -> int | None:
    """Return the accepted time-step (to forbid re-use of the same code) or None."""
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return None
    totp = pyotp.TOTP(secret)
    now_step = int(time.time()) // totp.interval
    for step in (now_step, now_step - 1, now_step + 1):  # +/- 30 s drift
        if last_used_step is not None and step <= last_used_step:
            continue
        if pyotp.utils.strings_equal(totp.generate_otp(step), code):
            return step
    return None

