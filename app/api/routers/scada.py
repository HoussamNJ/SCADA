import csv
import io

from fastapi import APIRouter, Depends, Header
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import require
from app.api.schemas import CommandIn
from app.decision.policy import REQUIREMENTS_TEXT, Level
from app.scada.plant import BYPASSABLE, CATALOG, REAGENTS, SENSORS, THRESHOLDS, plant
from app.services import stepup_service
from app.services.context import Principal
from app.storage import audit
from app.storage.db import get_identity_db

router = APIRouter(prefix="/api/scada", tags=["3. SCADA (station de traitement d'eau)"])


@router.get("/state")
def state(p: Principal = Depends(require("scada:read"))):
    return plant.snapshot()


@router.get("/catalog")
def catalog(p: Principal = Depends(require("scada:read"))):
    from app.security.rbac import has_permission
    from app.decision.policy import LEVEL_PERMISSION
    return {"commands": [{"action": c.action, "label": c.label, "category": c.category,
                          "level": c.level.value, "why": c.why, "requirements": REQUIREMENTS_TEXT[c.level],
                          "allowed": has_permission(p.role, LEVEL_PERMISSION[c.level])}
                         for c in CATALOG.values()],
            "options": {"reagents": {k: {"min": v[0], "max": v[1], "unit": v[2]} for k, v in REAGENTS.items()},
                        "bypassable": BYPASSABLE, "sensors": SENSORS,
                        "thresholds": {k: {"min": v[0], "max": v[1]} for k, v in THRESHOLDS.items()},
                        "pumps": ["P1", "P2", "P3"]}}


@router.get("/history.csv")
def export_history(p: Principal = Depends(require("scada:read"))):
    rows = plant.export_history()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["ts", "chlore_residuel", "ph", "turbidite", "debit_m3h"])
    w.writeheader()
    w.writerows(rows)
    audit.record("SCADA", "HISTORY_EXPORTED", "success", actor_id=p.id, source_ip=p.ip, rows=len(rows))
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=historique.csv"})


@router.post("/commands")
def execute(body: CommandIn, p: Principal = Depends(require("scada:read")),
            x_stepup_token: str | None = Header(default=None),
            db: Session = Depends(get_identity_db)):
    """Execute a command. LOW/HIGH/CRITICAL require the X-StepUp-Token from /api/stepup/verify."""
    cmd, clean = stepup_service.authorise(p, body.action, body.params)
    if cmd.level == Level.READ:
        return {"executed": True, "result": plant.snapshot()}
    ph = stepup_service.params_digest(clean)
    try:
        proof = stepup_service.consume_stepup(db, p, x_stepup_token, cmd.action, ph)
    except Exception as e:
        audit.record("SCADA", "COMMAND_DENIED", "denied", actor_id=p.id, source_ip=p.ip, action=cmd.action,
                     level=cmd.level.value, reason=getattr(e, "code", "error"))
        raise
    change = plant.execute(cmd.action, clean, p.user.username)
    audit.record("SCADA", "COMMAND_EXECUTED", "success", actor_id=p.id, source_ip=p.ip, action=cmd.action,
                 level=cmd.level.value, params=clean, amr=proof["amr"], degraded=proof.get("deg"),
                 challenge=proof["cid"], change=change)
    return {"executed": True, "action": cmd.action, "level": cmd.level.value, "change": change,
            "degraded": proof.get("deg"), "amr": proof["amr"]}
