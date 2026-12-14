"""Identity lifecycle: suspension, reactivation, revocation (end of clearance), template
deletion / renewal, erasure, and the retention policy."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.biometrics.fingerprint import MODALITY as FINGERPRINT_MODALITY
from app.config import settings
from app.core.errors import AppError, AuthorizationError
from app.services.auth_service import needs_biometrics, revoke_sessions
from app.services.context import Principal
from app.services.enrolment_service import get_user
from app.storage import audit
from app.storage.models import Challenge, ConsumedToken, SessionRecord, User, UserStatus, utcnow
from app.storage.vault import vault


def _no_self(actor: Principal, user: User) -> None:
    if actor.id == user.id:
        raise AuthorizationError("Séparation des tâches : un administrateur ne peut pas modifier "
                                 "son propre compte.", code="self_modification")


def suspend(db: Session, actor: Principal, user_id: int, reason: str) -> User:
    user = get_user(db, user_id)
    _no_self(actor, user)
    if user.status == UserStatus.REVOKED:
        raise AppError("Compte déjà révoqué.")
    user.status = UserStatus.SUSPENDED
    db.commit()
    n = revoke_sessions(db, user.id)
    audit.record("ADMIN", "USER_SUSPENDED", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip, reason=reason, sessions_revoked=n)
    return user


def reactivate(db: Session, actor: Principal, user_id: int) -> User:
    user = get_user(db, user_id)
    _no_self(actor, user)
    if user.status != UserStatus.SUSPENDED:
        raise AppError("Seul un compte suspendu peut être réactivé.")
    complete = not needs_biometrics(user.role) or bool(vault.modalities(user.subject_id))
    user.status = UserStatus.ACTIVE if complete else UserStatus.PENDING
    user.failed_attempts, user.locked_until = 0, None
    db.commit()
    audit.record("ADMIN", "USER_REACTIVATED", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip, status=user.status)
    return user


def unlock(db: Session, actor: Principal, user_id: int) -> User:
    user = get_user(db, user_id)
    _no_self(actor, user)
    user.failed_attempts, user.locked_until = 0, None
    db.commit()
    audit.record("ADMIN", "USER_UNLOCKED", "success", actor_id=actor.id, target_id=user.id, source_ip=actor.ip)
    return user


def revoke(db: Session, actor: Principal, user_id: int, reason: str) -> dict:
    """End of clearance: biometric templates and TOTP secret are destroyed immediately."""
    user = get_user(db, user_id)
    _no_self(actor, user)
    deleted = vault.delete(user.subject_id)
    user.status = UserStatus.REVOKED
    user.totp_secret_enc = None
    user.revoked_at = utcnow()
    db.commit()
    n = revoke_sessions(db, user.id)
    audit.record("ADMIN", "USER_REVOKED", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip, reason=reason, templates_deleted=deleted, sessions_revoked=n)
    return {"templates_deleted": deleted, "sessions_revoked": n}


def delete_template(db: Session, actor: Principal, user_id: int, modality: str) -> dict:
    if modality not in {"face", FINGERPRINT_MODALITY}:
        raise AppError("Modalité inconnue.")
    user = get_user(db, user_id)
    n = vault.delete(user.subject_id, modality)
    if user.status == UserStatus.ACTIVE and needs_biometrics(user.role) and not vault.modalities(user.subject_id):
        user.status = UserStatus.PENDING
        db.commit()
    audit.record("BIO", "TEMPLATE_DELETED", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip, modality=modality, deleted=n)
    return {"deleted": n, "status": user.status}


def erase_identity(db: Session, actor: Principal, user_id: int) -> None:
    """Right to erasure once revoked: identity is anonymised; audit keeps the numeric id only
    (legal retention of security logs)."""
    user = get_user(db, user_id)
    _no_self(actor, user)
    if user.status != UserStatus.REVOKED:
        raise AppError("Révoquez le compte avant de l'effacer.")
    vault.delete(user.subject_id)
    user.username = f"erased-{user.id}"
    user.display_name = "(identité effacée)"
    user.password_hash = None
    user.totp_secret_enc = None
    user.notice_version = None
    db.commit()
    audit.record("PRIVACY", "IDENTITY_ERASED", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip)


def run_retention(db: Session, actor_id: int | None = None) -> dict:
    now = utcnow()
    c = db.execute(delete(Challenge).where(
        Challenge.created_at < now - timedelta(hours=settings.CHALLENGE_RETENTION_HOURS))).rowcount
    t = db.execute(delete(ConsumedToken).where(ConsumedToken.expires_at < now)).rowcount
    s = db.execute(delete(SessionRecord).where(SessionRecord.expires_at < now - timedelta(days=1))).rowcount
    db.commit()
    a = audit.purge_older_than(settings.AUDIT_RETENTION_DAYS)
    uploads = vault.expire_fingerprint_uploads(now)
    result = {"challenges": c or 0, "consumed_tokens": t or 0, "sessions": s or 0, "audit_events": a,
              "fingerprint_uploads": uploads}
    audit.record("PRIVACY", "RETENTION_PURGE", "success", actor_id=actor_id, **result)
    return result
