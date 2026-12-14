from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import active_principal
from app.api.schemas import ChallengeIn, VerifyIn
from app.services import stepup_service
from app.services.context import Principal
from app.storage.db import get_identity_db

router = APIRouter(prefix="/api/stepup", tags=["2. Authentification renforcée (1:1)"])


@router.post("/challenge")
def challenge(body: ChallengeIn, p: Principal = Depends(active_principal), db: Session = Depends(get_identity_db)):
    """Issue a single-use challenge bound to the action + exact parameters."""
    return stepup_service.create_challenge(db, p, body.action, body.params)


@router.post("/verify")
def verify(body: VerifyIn, p: Principal = Depends(active_principal), db: Session = Depends(get_identity_db)):
    """Biometric 1:1 verification + multi-frame fusion + liveness + policy -> single-use step-up token."""
    return stepup_service.verify(db, p, challenge_id=body.challenge_id, nonce=body.nonce, ts=body.ts,
                                 frames=body.frames, otp=body.otp,
                                 workstation_id=body.workstation_id, signature=body.signature,
                                 fingerprint_image=body.fingerprint)
