"""Step-up authentication for SCADA commands (the heart of the chain of trust).

  1. challenge : server draws nonce + random head-turn direction, bound to
                 (user, session, action, exact parameters), single use, short TTL.
  2. verify    : workstation signature over the challenge and image digests, then 1:1
                 face comparison against the user's OWN encrypted template (multi-frame
                 fusion), liveness, TOTP when required, risk policy -> single-use step-up token.
  3. consume   : the SCADA endpoint accepts the token once, for that action+params only.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
from datetime import timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.biometrics import fingerprint, fusion, liveness
from app.biometrics.face import QUALITY_MESSAGES, cosine, face_engine
from app.biometrics.samples import b64_to_bytes, decode_image, digest_samples
from app.config import settings
from app.core.errors import AcquisitionError, AppError, AuthenticationError, AuthorizationError, ReplayError
from app.decision import policy
from app.decision.policy import LEVEL_PERMISSION, Level
from app.scada.plant import get_command
from app.security import tokens, workstation
from app.security.crypto import constant_time_eq, sha256_hex
from app.security.rbac import has_permission
from app.services import auth_service
from app.services.context import Principal
from app.storage import audit
from app.storage.models import Challenge, ConsumedToken, UserStatus, Workstation, aware, utcnow
from app.storage.vault import vault

logger = logging.getLogger("bioauth.stepup")
LIVENESS_IDENTITY_MIN = 0.20
MIN_SCORED_FRAMES = 2


def params_digest(params: dict) -> str:
    return sha256_hex(json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def authorise(p: Principal, action: str, params: dict):
    cmd = get_command(action)
    perm = LEVEL_PERMISSION[cmd.level]
    if not has_permission(p.role, perm):
        audit.record("SCADA", "COMMAND_DENIED", "denied", actor_id=p.id, source_ip=p.ip, action=action,
                     level=cmd.level.value, reason="rbac", role=p.role)
        raise AuthorizationError(f"Votre rôle n'autorise pas les commandes de niveau {cmd.level.value}.")
    return cmd, cmd.validate(params)


# --------------------------------------------------------------------------- challenge
def create_challenge(db: Session, p: Principal, action: str, params: dict) -> dict:
    cmd, clean = authorise(p, action, params)
    if cmd.level == Level.READ:
        raise AppError("Cette commande ne nécessite pas de renforcement.", code="no_stepup_needed")
    if p.user.status != UserStatus.ACTIVE:
        raise AuthorizationError("Enrôlement biométrique incomplet : commande impossible.",
                                 code="not_enrolled")
    auth_service.ensure_not_locked(p.user)
    modalities = vault.modalities(p.user.subject_id)
    fusion_required = cmd.level == Level.CRITICAL and settings.CRITICAL_REQUIRES_FUSION
    if fusion_required and not {"face", fingerprint.MODALITY} <= set(modalities):
        raise AuthorizationError("Commande critique : la fusion visage + empreinte est obligatoire. "
                                 "Faites enrôler votre empreinte digitale par l'administrateur sécurité.",
                                 code="fusion_enrolment_required")
    nonce = secrets.token_urlsafe(24)
    ch = Challenge(id=secrets.token_urlsafe(16), user_id=p.id, sid=p.sid, nonce_hash=sha256_hex(nonce.encode()),
                   action=action, params_hash=params_digest(clean), level=cmd.level.value,
                   liveness_action=liveness.random_action(),
                   expires_at=utcnow() + timedelta(seconds=settings.CHALLENGE_TTL_SECONDS))
    db.add(ch)
    db.commit()
    audit.record("AUTH", "STEPUP_CHALLENGE", "info", actor_id=p.id, source_ip=p.ip, action=action,
                 level=cmd.level.value, challenge=ch.id)
    return {
        "challenge_id": ch.id, "nonce": nonce, "action": action, "label": cmd.label,
        "level": cmd.level.value, "params": clean, "params_hash": ch.params_hash,
        "requirements": policy.REQUIREMENTS_TEXT[cmd.level],
        "liveness": {"action": ch.liveness_action, "instruction": liveness.ACTIONS[ch.liveness_action]},
        "workstation_required": settings.REQUIRE_WORKSTATION_SIGNATURE,
        "otp_required": policy.otp_required(cmd.level),
        "otp_available": auth_service.totp_enabled(p.user),
        "face_available": "face" in modalities,
        "fingerprint_available": cmd.level != Level.CRITICAL and fingerprint.MODALITY in modalities,
        "fusion_available": "face" in modalities and fingerprint.MODALITY in modalities,
        "fusion_required": fusion_required,
        "fingerprint_max_bytes": settings.MAX_IMAGE_BYTES,
        "expires_in": settings.CHALLENGE_TTL_SECONDS, "server_time": int(time.time()),
    }


def _consume_challenge(db: Session, p: Principal, challenge_id: str, nonce: str) -> Challenge:
    ch = db.get(Challenge, challenge_id)
    if ch is None or ch.user_id != p.id or ch.sid != p.sid:
        raise ReplayError("Défi inconnu ou n'appartenant pas à cette session.", code="challenge_invalid")
    if ch.used_at is not None:
        audit.record("SECURITY", "REPLAY_ATTEMPT", "denied", actor_id=p.id, source_ip=p.ip,
                     challenge=challenge_id)
        raise ReplayError("Défi déjà utilisé : tentative de rejeu bloquée.")
    if aware(ch.expires_at) < utcnow():
        raise ReplayError("Défi expiré, recommencez.", code="challenge_expired")
    if not constant_time_eq(sha256_hex(nonce.encode()), ch.nonce_hash):
        raise ReplayError("Nonce invalide.", code="challenge_invalid")
    ch.used_at = utcnow()          # burn it BEFORE processing: concurrent replays fail too
    db.commit()
    return ch


# --------------------------------------------------------------------------- face
def _face(subject_id: str, frames: list[str], action: str, threshold: float) -> dict:
    template = vault.load(subject_id, "face")
    if template is None:
        return {"acquired": False, "error": "Aucun gabarit visage enrôlé."}
    obs, payloads, errors = [], set(), []
    for f in frames[: settings.MAX_FRAMES]:
        try:
            o = face_engine.analyse(decode_image(b64_to_bytes(f, settings.MAX_IMAGE_BYTES, "image")),
                                    strict=False)
            obs.append(o)
            payloads.add(hashlib.sha256(f.encode()).digest())
        except AcquisitionError as e:
            errors.append(e.code)
    if not obs:
        return {"acquired": False, "error": "Aucun visage exploitable (masque, éclairage, cadrage ?)",
                "errors": errors[:5]}
    sims = [cosine(o.embedding, template) for o in obs]
    yaws = [round(o.yaw, 3) for o in obs]
    # only good-quality frontal frames are scored: whole face in the image, large enough,
    # sharp, well exposed. Degraded captures (cut-off, tiny, blurred faces) give unreliable
    # embeddings and must not be able to produce a match.
    good, issues = [], []
    for s_, o in zip(sims, obs):
        if abs(o.yaw) > settings.LIVENESS_YAW_FRONTAL * 1.5:
            continue
        frame_issues = o.metrics.get("issues", ["unknown_quality"])
        if frame_issues:
            issues.extend(frame_issues)
        else:
            good.append(s_)
    if len(good) < MIN_SCORED_FRAMES:
        main = max(set(issues), key=issues.count) if issues else None
        return {"acquired": False, "yaw": yaws, "frames": len(obs),
                "error": f"Seulement {len(good)} image(s) de face de qualité suffisante (minimum "
                         f"{MIN_SCORED_FRAMES}). " + QUALITY_MESSAGES.get(main, "Regardez la caméra, de face.")}
    frontal = sorted(good, reverse=True)
    # multi-instance fusion: mean of the k best frontal frames (more stable than one frame)
    score = float(sum(frontal[: settings.MULTI_FRAME_TOP_K]) / len(frontal[: settings.MULTI_FRAME_TOP_K]))
    live = liveness.evaluate(action, obs, len(payloads))
    same_person = min(sims) >= LIVENESS_IDENTITY_MIN
    if live.passed and not same_person:
        live = liveness.LivenessResult(False, "Identité différente au cours du défi.", live.yaw_series)
    return {"acquired": True, "score": round(score, 4), "threshold": threshold,
            "match": score >= threshold, "liveness": live.passed,
            "liveness_reason": live.reason, "yaw": live.yaw_series, "frames": len(obs),
            "frontal_frames": len(frontal), "quality": round(max(o.quality for o in obs), 3)}


# --------------------------------------------------------------------------- verify
def verify(db: Session, p: Principal, *, challenge_id: str, nonce: str, ts: int, frames: list[str],
           otp: str | None, workstation_id: str | None, signature: str | None,
           fingerprint_image: str | None = None) -> dict:
    auth_service.ensure_not_locked(p.user)
    ch = _consume_challenge(db, p, challenge_id, nonce)
    level = Level(ch.level)
    if abs(int(time.time()) - int(ts)) > settings.CLOCK_SKEW_SECONDS:
        raise ReplayError("Horodatage hors fenêtre autorisée.", code="stale_request")
    multimodal = fingerprint_image is not None and bool(frames)
    if fingerprint_image is not None and not frames and level == Level.CRITICAL:
        raise AuthorizationError("Commande critique : fusion visage + empreinte et code TOTP requis "
                                 "(l'empreinte n'est acceptée qu'en fusion avec le visage).",
                                 code="fingerprint_not_allowed")

    factors: set[str] = {"pwd"}
    warnings: list[str] = []

    # -- 1. workstation proof-of-possession (cheap, checked first) ----------------
    ws_name = None
    if workstation_id and signature:
        ws = db.get(Workstation, workstation_id)
        if ws is None or not ws.active:
            raise AuthenticationError("Poste de contrôle inconnu ou révoqué.", code="workstation_invalid")
        samples = list(frames) + ([f"fingerprint:{fingerprint_image}"] if fingerprint_image is not None else [])
        msg = workstation.canonical_message(challenge_id=ch.id, nonce=nonce, action=ch.action,
                                            params_hash=ch.params_hash, user_id=p.id, ts=int(ts),
                                            samples_digest=digest_samples(samples))
        try:
            workstation.verify_signature(ws.public_key_spki, msg, signature)
        except AuthenticationError:
            audit.record("SECURITY", "BAD_WORKSTATION_SIGNATURE", "denied", actor_id=p.id, source_ip=p.ip,
                         workstation=workstation_id, challenge=ch.id)
            raise
        factors.add("device")
        ws_name = ws.name
    elif settings.REQUIRE_WORKSTATION_SIGNATURE:
        audit.record("SECURITY", "NO_WORKSTATION_PROOF", "denied", actor_id=p.id, source_ip=p.ip,
                     action=ch.action, challenge=ch.id)
        raise AuthenticationError("Commande refusée : la requête ne provient pas d'un poste de "
                                  "contrôle enregistré.", code="workstation_required")

    # -- 2. face, 1:1 against the claimed identity only ------------------------------
    threshold = settings.FACE_THRESHOLD_CRITICAL if level == Level.CRITICAL else settings.FACE_THRESHOLD
    face_r = _face(p.user.subject_id, frames, ch.liveness_action, threshold) if frames else None
    if face_r and face_r["acquired"] and not multimodal:
        if face_r["score"] >= settings.FACE_THRESHOLD:
            factors.add("face")
            if face_r["liveness"]:
                factors.add("face_live")
        if face_r["match"] and face_r["liveness"] and face_r["score"] >= settings.FACE_THRESHOLD_CRITICAL:
            factors.add("face_strict_live")

    fingerprint_r = None
    if fingerprint_image is not None:
        reference = vault.load(p.user.subject_id, fingerprint.MODALITY)
        if reference is None:
            raise AcquisitionError("Aucune empreinte digitale enrôlée.", code="fingerprint_not_enrolled")
        try:
            raw = b64_to_bytes(fingerprint_image, settings.MAX_IMAGE_BYTES, "empreinte")
            sample = fingerprint.extract(raw)
            vault.remember_fingerprint_upload(raw)
        except AppError as exc:
            audit.record("BIO", "STEPUP_FINGERPRINT_FAILED", "failure", actor_id=p.id, source_ip=p.ip,
                         action=ch.action, level=level.value, challenge=ch.id, code=exc.code)
            raise
        matches = fingerprint.count_matches(reference, sample)
        fingerprint_r = {"matches": matches, "minimum": fingerprint.MIN_MATCHES,
                         "match": matches >= fingerprint.MIN_MATCHES}

    # -- 2b. multimodal score-level fusion (face + fingerprint) ------------------------
    # The decision rests on the fused score, plus a face floor (LOW/HIGH) or the face threshold
    # (CRITICAL), so that a fake fingerprint shown with another person's face is not enough.
    # If the face could not be acquired, fusion is impossible: the request is handled as
    # fingerprint-only.
    fusion_r = None
    if multimodal and face_r and face_r["acquired"]:
        fused = fusion.fuse(face_r["score"], fingerprint_r["matches"])
        fusion_r = {"score": round(fused, 4), "threshold": settings.FUSION_THRESHOLD,
                    "threshold_critical": settings.FUSION_THRESHOLD_CRITICAL,
                    "face_score": face_r["score"], "fingerprint_matches": fingerprint_r["matches"],
                    "face_floor": settings.FUSION_FACE_FLOOR,
                    "match": fused >= settings.FUSION_THRESHOLD and face_r["score"] >= settings.FUSION_FACE_FLOOR}
        if fusion_r["match"]:
            factors.add("multimodal")
            if face_r["liveness"]:
                factors.add("multimodal_live")
        if (fused >= settings.FUSION_THRESHOLD_CRITICAL and face_r["liveness"]
                and face_r["score"] >= settings.FACE_THRESHOLD):
            factors.add("multimodal_strict_live")
    elif multimodal and level == Level.CRITICAL:
        fingerprint_r["match"] = False   # no face: fingerprint alone never satisfies CRITICAL
    fingerprint_only = fingerprint_r is not None and fusion_r is None
    if fingerprint_only and fingerprint_r["match"]:
        factors.add(fingerprint.MODALITY)

    # -- 3. alternative factor -------------------------------------------------------
    if otp and (not fingerprint_only or fingerprint_r["match"] and level in (Level.HIGH, Level.CRITICAL)):
        if auth_service.verify_user_otp(db, p.user, otp):
            factors.add("otp")
        else:
            warnings.append("Code TOTP invalide.")

    face_ok = bool(face_r and face_r["acquired"])
    # nothing usable AND no code submitted -> acquisition error (no penalty). A submitted but
    # wrong TOTP falls through to the policy and counts as a failure (anti brute-force).
    if not face_ok and fingerprint_r is None and not otp:
        audit.record("BIO", "STEPUP_ACQUISITION_FAILED", "failure", actor_id=p.id, source_ip=p.ip,
                     action=ch.action, level=level.value, challenge=ch.id,
                     face_error=(face_r or {}).get("error"), yaw=(face_r or {}).get("yaw"))
        raise AcquisitionError("Aucun échantillon exploitable. " + ((face_r or {}).get("error") or "") +
                               " Vous pouvez réessayer ou utiliser le mode dégradé (TOTP).",
                               code="acquisition_failed", details={"face": face_r})

    decision = policy.evaluate(level, factors, fingerprint_selected=fingerprint_only)
    details = {"action": ch.action, "level": level.value, "challenge": ch.id, "factors": sorted(factors),
               "face_score": (face_r or {}).get("score"), "face_threshold": threshold,
               "face_liveness": (face_r or {}).get("liveness"),
               "liveness_reason": (face_r or {}).get("liveness_reason"), "yaw": (face_r or {}).get("yaw"),
               "face_error": (face_r or {}).get("error"), "degraded": decision.degraded,
               "workstation": ws_name}
    result = {"granted": decision.granted, "degraded": decision.degraded, "reason": decision.reason,
              "level": level.value, "factors": sorted(factors), "warnings": warnings, "face": face_r}
    if fingerprint_r is not None:
        details["fingerprint_matches"] = fingerprint_r["matches"]
        result["fingerprint"] = fingerprint_r
    if fusion_r is not None:
        details["fusion_score"] = fusion_r["score"]
        result["fusion"] = fusion_r

    if not decision.granted:
        auth_service.register_failure(db, p.user, p.ip, "STEPUP")
        audit.record("AUTH", "STEPUP", "failure", actor_id=p.id, source_ip=p.ip, reason=decision.reason,
                     **details)
        return result

    p.user.failed_attempts = 0
    db.commit()
    token, jti = tokens.stepup_token(p.id, p.sid, ch.action, ch.params_hash, level.value,
                                     sorted(factors), ch.id, decision.degraded)
    audit.record("AUTH", "STEPUP", "success", actor_id=p.id, source_ip=p.ip, jti=jti, **details)
    result.update({"step_up_token": token, "expires_in": settings.STEPUP_TTL_SECONDS})
    return result


def consume_stepup(db: Session, p: Principal, token: str | None, action: str, params_hash: str) -> dict:
    if not token:
        raise AuthenticationError("Authentification renforcée requise pour cette commande.",
                                  code="stepup_required")
    payload = tokens.decode(token, "stepup")
    if payload["sub"] != str(p.id) or payload.get("sid") != p.sid:
        raise AuthenticationError("Jeton de renforcement émis pour une autre session.", code="token_invalid")
    if payload.get("act") != action or payload.get("ph") != params_hash:
        audit.record("SECURITY", "STEPUP_MISUSE", "denied", actor_id=p.id, source_ip=p.ip,
                     token_action=payload.get("act"), requested_action=action)
        raise AuthorizationError("Le jeton ne couvre pas cette commande ou ces paramètres "
                                 "(ce que vous validez est ce qui est exécuté).", code="stepup_mismatch")
    if db.get(ConsumedToken, payload["jti"]) is not None:
        audit.record("SECURITY", "REPLAY_ATTEMPT", "denied", actor_id=p.id, source_ip=p.ip, jti=payload["jti"])
        raise ReplayError("Jeton de renforcement déjà utilisé : rejeu bloqué.")
    db.add(ConsumedToken(jti=payload["jti"], expires_at=utcnow() + timedelta(seconds=settings.STEPUP_TTL_SECONDS + 60)))
    try:
        db.commit()
    except IntegrityError:  # concurrent double-spend of the same token
        db.rollback()
        raise ReplayError("Jeton de renforcement déjà utilisé : rejeu bloqué.")
    return payload
