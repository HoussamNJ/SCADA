from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require
from app.api.routers.auth import profile
from app.api.schemas import EnrolFaceIn, EnrolFingerprintIn, ReasonIn, UserCreateIn, WorkstationIn
from app.core.errors import ConflictError, NotFoundError
from app.security import workstation as ws_crypto
from app.security.rbac import ROLE_LABELS
from app.services import enrolment_service as enrol
from app.services import lifecycle_service as life
from app.services.context import Principal
from app.storage import audit
from app.storage.db import get_identity_db
from app.storage.models import User, Workstation, aware, utcnow
from app.storage.vault import vault

router = APIRouter(prefix="/api/admin", tags=["4. Administration des identités"])


def _user_view(u: User) -> dict:
    lu = aware(u.locked_until)
    return {**profile(u), "locked": bool(lu and lu > utcnow()),
            "templates": [m.__dict__ for m in vault.metadata(u.subject_id)]}


@router.get("/roles")
def roles(p: Principal = Depends(require("users:manage"))):
    return [{"value": r.value, "label": l} for r, l in ROLE_LABELS.items()]


@router.get("/users")
def list_users(p: Principal = Depends(require("users:manage")), db: Session = Depends(get_identity_db)):
    return [_user_view(u) for u in db.scalars(select(User).order_by(User.id)).all()]


@router.post("/users", status_code=201)
def create_user(body: UserCreateIn, p: Principal = Depends(require("users:manage")),
                db: Session = Depends(get_identity_db)):
    return _user_view(enrol.create_user(db, p, body.username, body.display_name, body.role,
                                        body.initial_password, body.clearance_days))


@router.get("/users/{user_id}")
def get_user(user_id: int, p: Principal = Depends(require("users:manage")), db: Session = Depends(get_identity_db)):
    """Authorised consultation: template METADATA only - vectors are never exposed by the API."""
    return _user_view(enrol.get_user(db, user_id))


@router.post("/users/{user_id}/notice")
def acknowledge_notice(user_id: int, p: Principal = Depends(require("bio:enrol")),
                       db: Session = Depends(get_identity_db)):
    return _user_view(enrol.acknowledge_notice(db, p, user_id))


@router.post("/users/{user_id}/enrol/face")
def enrol_face(user_id: int, body: EnrolFaceIn, p: Principal = Depends(require("bio:enrol")),
               db: Session = Depends(get_identity_db)):
    return enrol.enrol_face(db, p, user_id, body.frames)


@router.post("/users/{user_id}/enrol/fingerprint")
def enrol_fingerprint(user_id: int, body: EnrolFingerprintIn, p: Principal = Depends(require("bio:enrol")),
                      db: Session = Depends(get_identity_db)):
    return enrol.enrol_fingerprint(db, p, user_id, body.fingerprint)


@router.delete("/users/{user_id}/templates/{modality}")
def delete_template(user_id: int, modality: str, p: Principal = Depends(require("bio:revoke")),
                    db: Session = Depends(get_identity_db)):
    return life.delete_template(db, p, user_id, modality)


@router.post("/users/{user_id}/suspend")
def suspend(user_id: int, body: ReasonIn, p: Principal = Depends(require("users:manage")),
            db: Session = Depends(get_identity_db)):
    return _user_view(life.suspend(db, p, user_id, body.reason))


@router.post("/users/{user_id}/reactivate")
def reactivate(user_id: int, p: Principal = Depends(require("users:manage")), db: Session = Depends(get_identity_db)):
    return _user_view(life.reactivate(db, p, user_id))


@router.post("/users/{user_id}/unlock")
def unlock(user_id: int, p: Principal = Depends(require("users:manage")), db: Session = Depends(get_identity_db)):
    return _user_view(life.unlock(db, p, user_id))


@router.post("/users/{user_id}/revoke")
def revoke(user_id: int, body: ReasonIn, p: Principal = Depends(require("bio:revoke")),
           db: Session = Depends(get_identity_db)):
    return life.revoke(db, p, user_id, body.reason)


@router.delete("/users/{user_id}")
def erase(user_id: int, p: Principal = Depends(require("users:manage")), db: Session = Depends(get_identity_db)):
    life.erase_identity(db, p, user_id)
    return {"ok": True}


# ---- workstations ---------------------------------------------------------------
@router.get("/workstations")
def list_workstations(p: Principal = Depends(require("workstations:manage")), db: Session = Depends(get_identity_db)):
    return [{"id": w.id, "name": w.name, "location": w.location, "fingerprint": w.fingerprint,
             "active": w.active, "created_at": w.created_at, "revoked_at": w.revoked_at}
            for w in db.scalars(select(Workstation).order_by(Workstation.created_at)).all()]


@router.post("/workstations", status_code=201)
def register_workstation(body: WorkstationIn, p: Principal = Depends(require("workstations:manage")),
                         db: Session = Depends(get_identity_db)):
    ws_crypto.load_public_key(body.public_key_spki)
    fp = ws_crypto.fingerprint(body.public_key_spki)
    if db.scalar(select(Workstation).where(Workstation.fingerprint == fp)):
        raise ConflictError("Cette clé de poste est déjà enregistrée.")
    w = Workstation(name=body.name, location=body.location, public_key_spki=body.public_key_spki,
                    fingerprint=fp, registered_by=p.id)
    db.add(w)
    db.commit()
    audit.record("ADMIN", "WORKSTATION_REGISTERED", "success", actor_id=p.id, source_ip=p.ip,
                 workstation=w.id, name=w.name, fingerprint=fp)
    return {"id": w.id, "name": w.name, "fingerprint": fp}


@router.post("/workstations/{ws_id}/revoke")
def revoke_workstation(ws_id: str, p: Principal = Depends(require("workstations:manage")),
                       db: Session = Depends(get_identity_db)):
    w = db.get(Workstation, ws_id)
    if not w:
        raise NotFoundError("Poste introuvable.")
    w.active, w.revoked_at = False, utcnow()
    db.commit()
    audit.record("ADMIN", "WORKSTATION_REVOKED", "success", actor_id=p.id, source_ip=p.ip, workstation=w.id)
    return {"ok": True}


@router.post("/retention/run")
def retention(p: Principal = Depends(require("retention:run")), db: Session = Depends(get_identity_db)):
    return life.run_retention(db, p.id)
