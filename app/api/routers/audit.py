from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require
from app.services.context import Principal
from app.storage import audit
from app.storage.db import get_identity_db
from app.storage.models import User

router = APIRouter(prefix="/api/audit", tags=["5. Audit et traçabilité"])


@router.get("/events")
def events(limit: int = Query(200, le=1000), category: str | None = None, outcome: str | None = None,
           actor_id: int | None = None, before_seq: int | None = None,
           p: Principal = Depends(require("audit:read")), db: Session = Depends(get_identity_db)):
    rows = audit.query(limit, category, actor_id, outcome, before_seq)
    names = {u.id: u.username for u in db.scalars(select(User)).all()}
    for r in rows:
        r["actor"] = names.get(r["actor_id"])
        r["target"] = names.get(r["target_id"])
    return rows


@router.get("/verify")
def verify(p: Principal = Depends(require("audit:verify"))):
    result = audit.verify()
    audit.record("AUDIT", "CHAIN_VERIFIED", "success" if result["valid"] else "failure", actor_id=p.id,
                 source_ip=p.ip, **{k: v for k, v in result.items() if k != "head_hash"})
    return result


@router.get("/stats")
def stats(p: Principal = Depends(require("audit:read"))):
    return audit.stats()
