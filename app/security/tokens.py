"""JWT session tokens and single-use step-up (elevation) tokens.

Signing key = HKDF(master, 'jwt-hs256'), never the raw master key.
* session  : proves password authentication; server-side session record allows revocation.
* step-up  : proves a successful biometric challenge for ONE action + ONE parameter set,
             valid STEPUP_TTL_SECONDS, single use (jti recorded on consumption).
"""
from __future__ import annotations

import secrets
import time
from typing import Any

import jwt

from app.config import settings
from app.core.errors import AuthenticationError
from app.security.crypto import keys

ISSUER = "scada-bioauth"
AUDIENCE = "scada-hmi"
ALG = "HS256"


def _key() -> bytes:
    return keys.derive("jwt-hs256")


def issue(claims: dict[str, Any], ttl_seconds: int) -> str:
    now = int(time.time())
    payload = {"iss": ISSUER, "aud": AUDIENCE, "iat": now, "nbf": now,
               "exp": now + ttl_seconds, "jti": secrets.token_urlsafe(16), **claims}
    return jwt.encode(payload, _key(), algorithm=ALG)


def decode(token: str, expected_typ: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, _key(), algorithms=[ALG], audience=AUDIENCE, issuer=ISSUER,
                             leeway=5, options={"require": ["exp", "iat", "jti", "sub", "typ"]})
    except jwt.ExpiredSignatureError:
        raise AuthenticationError("Jeton expiré.", code="token_expired")
    except jwt.PyJWTError:
        raise AuthenticationError("Jeton invalide.", code="token_invalid")
    if payload.get("typ") != expected_typ:
        raise AuthenticationError("Type de jeton inattendu.", code="token_invalid")
    return payload


def session_token(user_id: int, sid: str, role: str) -> str:
    return issue({"sub": str(user_id), "sid": sid, "role": role, "typ": "session", "amr": ["pwd"]},
                 settings.SESSION_TTL_MINUTES * 60)


def stepup_token(user_id: int, sid: str, action: str, params_hash: str, level: str,
                 amr: list[str], challenge_id: str, degraded: bool) -> tuple[str, str]:
    tok = issue({"sub": str(user_id), "sid": sid, "typ": "stepup", "act": action, "ph": params_hash,
                 "acr": level, "amr": amr, "cid": challenge_id, "deg": degraded},
                settings.STEPUP_TTL_SECONDS)
    return tok, jwt.decode(tok, options={"verify_signature": False})["jti"]
