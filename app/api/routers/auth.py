from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_principal, login_limiter
from app.api.schemas import LoginIn, OtpIn, PasswordChangeIn, UserOut
from app.security.rbac import ROLE_LABELS, Role, permissions_of
from app.services import auth_service
from app.services.context import Principal
from app.storage.db import get_identity_db
from app.storage.vault import vault

router = APIRouter(prefix="/api/auth", tags=["1. Authentification"])


def profile(user) -> dict:
    return {**UserOut.model_validate(user).model_dump(mode="json"),
            "role_label": ROLE_LABELS.get(Role(user.role), user.role),
            "permissions": permissions_of(user.role),
            "totp_enabled": auth_service.totp_enabled(user),
            "biometric_role": auth_service.needs_biometrics(user.role),
            "enrolled_modalities": sorted(vault.modalities(user.subject_id))}


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_identity_db)):
    """Password (+ TOTP for admin/auditor roles) -> session token (level READ)."""
    ip = client_ip(request)
    login_limiter.check(ip or "unknown")
    out = auth_service.login(db, body.username, body.password, body.otp, ip)
    return {**{k: v for k, v in out.items() if k != "user"}, "user": profile(out["user"])}


@router.post("/logout")
def logout(p: Principal = Depends(current_principal), db: Session = Depends(get_identity_db)):
    auth_service.logout(db, p)
    return {"ok": True}


@router.get("/me")
def me(p: Principal = Depends(current_principal)):
    return profile(p.user)


@router.post("/password")
def change_password(body: PasswordChangeIn, p: Principal = Depends(current_principal),
                    db: Session = Depends(get_identity_db)):
    auth_service.change_password(db, p, body.current_password, body.new_password)
    return {"ok": True}


@router.post("/totp/enrol")
def totp_enrol(p: Principal = Depends(current_principal), db: Session = Depends(get_identity_db)):
    """Self-enrolment of the non-biometric alternative authenticator (secret shown once)."""
    return auth_service.totp_begin(db, p)


@router.post("/totp/confirm")
def totp_confirm(body: OtpIn, p: Principal = Depends(current_principal), db: Session = Depends(get_identity_db)):
    auth_service.totp_confirm(db, p, body.code)
    return {"ok": True}
