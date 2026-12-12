"""Password authentication, sessions, lockout, TOTP self-enrolment."""
from __future__ import annotations

import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.core.errors import AppError, AuthenticationError, LockedError
from app.security import passwords, tokens, totp
from app.security.rbac import BIOMETRIC_ROLES, Role
from app.services.context import Principal
from app.storage import audit
from app.storage.models import SessionRecord, User, UserStatus, aware, utcnow

MFA_LOGIN_ROLES = {Role.SECURITY_ADMIN.value, Role.AUDITOR.value}


def _fail(db: Session, user: User | None, ip: str | None, reason: str) -> None:
    if user is not None:
        user.failed_attempts += 1
        if user.failed_attempts >= settings.MAX_FAILED_ATTEMPTS:
            user.locked_until = utcnow() + timedelta(minutes=settings.LOCKOUT_MINUTES)
            audit.record("AUTH", "ACCOUNT_LOCKED", "denied", actor_id=user.id, source_ip=ip,
                         failed_attempts=user.failed_attempts, minutes=settings.LOCKOUT_MINUTES)
        db.commit()
    audit.record("AUTH", "LOGIN", "failure", actor_id=user.id if user else None, source_ip=ip,
                 reason=reason)


def register_failure(db: Session, user: User, ip: str | None, event: str, **details) -> None:
    """Shared by step-up: biometric failures also count towards lockout."""
    user.failed_attempts += 1
    locked = False
    if user.failed_attempts >= settings.MAX_FAILED_ATTEMPTS:
        user.locked_until = utcnow() + timedelta(minutes=settings.LOCKOUT_MINUTES)
        locked = True
    db.commit()
    if locked:
        audit.record("AUTH", "ACCOUNT_LOCKED", "denied", actor_id=user.id, source_ip=ip,
                     after=event, minutes=settings.LOCKOUT_MINUTES)


def ensure_not_locked(user: User) -> None:
    lu = aware(user.locked_until)
    if lu and lu > utcnow():
        mins = int((lu - utcnow()).total_seconds() // 60) + 1
        raise LockedError(f"Compte verrouillé suite à des échecs répétés. Réessayez dans {mins} min "
                          "ou contactez l'administrateur sécurité.")


def login(db: Session, username: str, password: str, otp: str | None, ip: str | None) -> dict:
    user = db.scalar(select(User).where(User.username == username.strip().lower()))
    generic = AuthenticationError("Identifiant ou mot de passe incorrect.")
    if user is None:
        passwords.verify_password(password, None)  # timing equalisation
        _fail(db, None, ip, "unknown_user")
        raise generic
    ensure_not_locked(user)
    if not passwords.verify_password(password, user.password_hash):
        _fail(db, user, ip, "bad_password")
        raise generic
    if user.status in (UserStatus.REVOKED, UserStatus.SUSPENDED):
        audit.record("AUTH", "LOGIN", "denied", actor_id=user.id, source_ip=ip, reason=user.status)
        raise AuthenticationError("Compte suspendu ou révoqué.", code="account_disabled")
    ce = aware(user.clearance_expires_at)
    if ce and ce < utcnow():
        user.status = UserStatus.SUSPENDED
        db.commit()
        audit.record("ADMIN", "CLEARANCE_EXPIRED", "info", target_id=user.id, source_ip=ip)
        raise AuthenticationError("Habilitation expirée : compte suspendu.", code="account_disabled")
    if user.role in MFA_LOGIN_ROLES and totp_enabled(user):
        if not otp:
            raise AuthenticationError("Code TOTP requis pour ce rôle.", code="otp_required")
        step = totp.verify(totp.open_secret(user.totp_secret_enc, user.id), otp, user.totp_last_step)
        if step is None:
            _fail(db, user, ip, "bad_otp")
            raise AuthenticationError("Code TOTP invalide.", code="otp_invalid")
        user.totp_last_step = step

    sid = secrets.token_urlsafe(24)
    db.add(SessionRecord(sid=sid, user_id=user.id,
                         expires_at=utcnow() + timedelta(minutes=settings.SESSION_TTL_MINUTES)))
    user.failed_attempts = 0
    user.locked_until = None
    db.commit()
    audit.record("AUTH", "LOGIN", "success", actor_id=user.id, source_ip=ip, amr=["pwd"] +
                 (["otp"] if otp else []))
    return {"access_token": tokens.session_token(user.id, sid, user.role), "token_type": "bearer",
            "expires_in": settings.SESSION_TTL_MINUTES * 60, "user": user}


def resolve_session(db: Session, token: str, ip: str | None) -> Principal:
    payload = tokens.decode(token, "session")
    rec = db.get(SessionRecord, payload.get("sid"))
    if rec is None or rec.revoked or aware(rec.expires_at) < utcnow() or str(rec.user_id) != payload["sub"]:
        raise AuthenticationError("Session expirée ou révoquée.", code="session_invalid")
    user = db.get(User, rec.user_id)
    if user is None or user.status in (UserStatus.REVOKED, UserStatus.SUSPENDED):
        raise AuthenticationError("Compte désactivé.", code="account_disabled")
    return Principal(user=user, sid=rec.sid, ip=ip)


def logout(db: Session, p: Principal) -> None:
    rec = db.get(SessionRecord, p.sid)
    if rec:
        rec.revoked = True
        db.commit()
    audit.record("AUTH", "LOGOUT", "success", actor_id=p.id, source_ip=p.ip)


def revoke_sessions(db: Session, user_id: int) -> int:
    rows = db.scalars(select(SessionRecord).where(SessionRecord.user_id == user_id,
                                                  SessionRecord.revoked.is_(False))).all()
    for r in rows:
        r.revoked = True
    db.commit()
    return len(rows)


def change_password(db: Session, p: Principal, current: str, new: str) -> None:
    if not passwords.verify_password(current, p.user.password_hash):
        audit.record("AUTH", "PASSWORD_CHANGE", "failure", actor_id=p.id, source_ip=p.ip)
        raise AuthenticationError("Mot de passe actuel incorrect.")
    passwords.check_policy(new)
    if current == new:
        raise AppError("Le nouveau mot de passe doit être différent.", code="weak_password")
    p.user.password_hash = passwords.hash_password(new)
    p.user.must_change_password = False
    db.commit()
    audit.record("AUTH", "PASSWORD_CHANGE", "success", actor_id=p.id, source_ip=p.ip)


def totp_begin(db: Session, p: Principal) -> dict:
    secret = totp.new_secret()
    # stored as "pending" until confirmed with a valid code
    p.user.totp_secret_enc = b"P" + totp.seal_secret(secret, p.user.id)
    db.commit()
    return totp.provisioning(secret, p.user.username)


def totp_confirm(db: Session, p: Principal, code: str) -> None:
    blob = p.user.totp_secret_enc
    if not blob or not blob.startswith(b"P"):
        raise AppError("Aucun enrôlement TOTP en cours.", code="totp_not_pending")
    secret = totp.open_secret(blob[1:], p.user.id)
    step = totp.verify(secret, code, None)
    if step is None:
        raise AppError("Code TOTP incorrect, réessayez.", code="otp_invalid")
    p.user.totp_secret_enc = blob[1:]
    p.user.totp_last_step = step
    db.commit()
    audit.record("AUTH", "TOTP_ENROLLED", "success", actor_id=p.id, source_ip=p.ip)


def totp_enabled(user: User) -> bool:
    return bool(user.totp_secret_enc) and not user.totp_secret_enc.startswith(b"P")


def verify_user_otp(db: Session, user: User, code: str) -> bool:
    if not totp_enabled(user):
        return False
    step = totp.verify(totp.open_secret(user.totp_secret_enc, user.id), code, user.totp_last_step)
    if step is None:
        return False
    user.totp_last_step = step
    db.commit()
    return True


def needs_biometrics(role: str) -> bool:
    try:
        return Role(role) in BIOMETRIC_ROLES
    except ValueError:
        return False
