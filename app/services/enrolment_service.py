"""Identity creation and biometric enrolment (performed by a security administrator,
in person, after the operator has received the information notice - law 09-08 art. 5)."""
from __future__ import annotations

from datetime import timedelta
from itertools import combinations

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.biometrics import face as face_mod, fingerprint
from app.biometrics.face import cosine, face_engine, l2n
from app.biometrics.samples import b64_to_bytes, decode_image
from app.config import settings
from app.core.errors import AcquisitionError, AppError, ConflictError, NotFoundError
from app.security import passwords
from app.security.rbac import Role
from app.services.auth_service import needs_biometrics
from app.services.context import Principal
from app.storage import audit
from app.storage.models import User, UserStatus, utcnow
from app.storage.vault import vault

MIN_FACE_SAMPLES = 3


def get_user(db: Session, user_id: int) -> User:
    u = db.get(User, user_id)
    if u is None:
        raise NotFoundError("Utilisateur introuvable.")
    return u


def create_user(db: Session, actor: Principal, username: str, display_name: str, role: str,
                initial_password: str, clearance_days: int | None) -> User:
    try:
        Role(role)
    except ValueError:
        raise AppError("Rôle inconnu.", code="bad_role")
    username = username.strip().lower()
    if db.scalar(select(User).where(User.username == username)):
        raise ConflictError("Identifiant déjà utilisé.")
    passwords.check_policy(initial_password)
    user = User(username=username, display_name=display_name.strip(), role=role,
                password_hash=passwords.hash_password(initial_password), must_change_password=True,
                status=UserStatus.PENDING if needs_biometrics(role) else UserStatus.ACTIVE,
                clearance_expires_at=(utcnow() + timedelta(days=clearance_days)) if clearance_days else None)
    db.add(user)
    db.commit()
    audit.record("ADMIN", "USER_CREATED", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip, role=role, clearance_days=clearance_days)
    return user


def acknowledge_notice(db: Session, actor: Principal, user_id: int) -> User:
    user = get_user(db, user_id)
    user.notice_version = settings.PRIVACY_NOTICE_VERSION
    user.notice_acknowledged_at = utcnow()
    db.commit()
    audit.record("PRIVACY", "NOTICE_ACKNOWLEDGED", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip, version=settings.PRIVACY_NOTICE_VERSION)
    return user


def _precheck(user: User, *, allow_previous_face_notice: bool = False) -> None:
    if not needs_biometrics(user.role):
        raise AppError("Ce rôle n'utilise pas la biométrie (minimisation des données).",
                       code="biometrics_not_needed")
    if user.status in (UserStatus.REVOKED,):
        raise AppError("Compte révoqué : enrôlement impossible.", code="account_disabled")
    accepted_notices = {settings.PRIVACY_NOTICE_VERSION}
    if allow_previous_face_notice and settings.PRIVACY_NOTICE_VERSION == "2026-12-v2":
        accepted_notices.add("2026-12-v1")
    if user.notice_version not in accepted_notices:
        raise AppError("La note d'information (loi 09-08) doit être remise et acquittée avant "
                       "l'enrôlement.", code="notice_required")


def _consistency(vectors: list[np.ndarray], minimum: float, what: str) -> float:
    sims = [cosine(a, b) for a, b in combinations(vectors, 2)]
    worst = min(sims)
    if worst < minimum:
        raise AcquisitionError(f"Échantillons {what} incohérents entre eux (similarité min {worst:.2f}) : "
                               "recommencez la capture dans de meilleures conditions.",
                               code="enrol_inconsistent")
    return float(np.mean(sims))


def _duplicate_check(db: Session, user: User, modality: str, template: np.ndarray, threshold: float,
                     actor: Principal) -> None:
    """1:N search restricted to enrolment: one person = one identity (anti-doublon)."""
    for subject_id, vec in vault.all_for_modality(modality, exclude_subject=user.subject_id):
        sim = cosine(template, vec)
        if sim >= threshold:
            other = db.scalar(select(User).where(User.subject_id == subject_id))
            audit.record("BIO", "ENROL_DUPLICATE", "denied", actor_id=actor.id, target_id=user.id,
                         source_ip=actor.ip, modality=modality, other_user=other.id if other else None,
                         similarity=round(sim, 3))
            raise ConflictError("Ce gabarit correspond déjà à une autre identité enrôlée "
                                "(contrôle anti-doublon 1:N).", code="duplicate_identity")


def _maybe_activate(db: Session, user: User, actor: Principal) -> None:
    if user.status == UserStatus.PENDING and vault.modalities(user.subject_id):
        user.status = UserStatus.ACTIVE
        db.commit()
        audit.record("ADMIN", "USER_ACTIVATED", "success", actor_id=actor.id, target_id=user.id,
                     source_ip=actor.ip, reason="enrolment_complete")


def enrol_face(db: Session, actor: Principal, user_id: int, frames: list[str]) -> dict:
    user = get_user(db, user_id)
    _precheck(user, allow_previous_face_notice=True)
    obs, errors = [], []
    for f in frames[: settings.MAX_FRAMES]:
        try:
            o = face_engine.analyse(decode_image(b64_to_bytes(f, settings.MAX_IMAGE_BYTES, "image")))
            if abs(o.yaw) <= 0.2:   # enrol frontal views only
                obs.append(o)
            else:
                errors.append("visage non frontal")
        except AcquisitionError as e:
            errors.append(e.message)
    if len(obs) < MIN_FACE_SAMPLES:
        audit.record("BIO", "ENROL_FACE", "failure", actor_id=actor.id, target_id=user.id,
                     source_ip=actor.ip, reason="fte", valid=len(obs), errors=errors[:5])
        raise AcquisitionError(f"Seulement {len(obs)} image(s) exploitable(s) sur {len(frames)} "
                               f"(minimum {MIN_FACE_SAMPLES}). " + (errors[0] if errors else ""),
                               code="fte_face")
    vecs = [o.embedding for o in obs]
    mean_sim = _consistency(vecs, settings.ENROL_CONSISTENCY_FACE, "visage")
    template = l2n(np.mean(vecs, axis=0))
    _duplicate_check(db, user, "face", template, settings.FACE_DUPLICATE_THRESHOLD, actor)
    quality = float(np.mean([o.quality for o in obs]))
    vault.store(user.subject_id, "face", face_mod.MODEL_VERSION, template, quality, len(obs))
    audit.record("BIO", "ENROL_FACE", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip, samples=len(obs), quality=round(quality, 3),
                 intra_similarity=round(mean_sim, 3), raw_samples_stored=False)
    _maybe_activate(db, user, actor)
    return {"modality": "face", "samples": len(obs), "quality": round(quality, 3),
            "intra_similarity": round(mean_sim, 3), "status": user.status}


def enrol_fingerprint(db: Session, actor: Principal, user_id: int, encoded: str) -> dict:
    user = get_user(db, user_id)
    _precheck(user)
    raw = b64_to_bytes(encoded, settings.MAX_IMAGE_BYTES, "empreinte")
    sample = fingerprint.extract(raw)
    for _, other in vault.all_for_modality(fingerprint.MODALITY, exclude_subject=user.subject_id):
        if fingerprint.count_matches(other, sample) >= fingerprint.MIN_MATCHES:
            audit.record("BIO", "ENROL_DUPLICATE", "denied", actor_id=actor.id, target_id=user.id,
                         source_ip=actor.ip, modality=fingerprint.MODALITY)
            raise ConflictError("Cette empreinte correspond déjà à une autre identité enrôlée.",
                                code="duplicate_identity")

    quality = min(len(sample) / fingerprint.MAX_FEATURES, 1.0)
    vault.store(user.subject_id, fingerprint.MODALITY, fingerprint.MODEL_VERSION, sample, quality, 1,
                fingerprint_upload=raw)
    audit.record("BIO", "ENROL_FINGERPRINT", "success", actor_id=actor.id, target_id=user.id,
                 source_ip=actor.ip, samples=1, keypoints=len(sample), raw_samples_stored=False)
    _maybe_activate(db, user, actor)
    return {"modality": fingerprint.MODALITY, "samples": 1, "status": user.status}

