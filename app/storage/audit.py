"""Append-only, tamper-evident audit trail.

Each event stores prev_hash and hash = HMAC-SHA256(K_audit, prev_hash || canonical_json(event)).
Modifying, deleting or inserting any row breaks the chain from that point; verify() reports
the first broken sequence number. K_audit is derived from the master key, so an attacker
with write access to audit.db alone cannot recompute a valid chain.
Biometric samples / templates are NEVER logged - only decisions, scores and context.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import DateTime, Integer, String, Text, delete, func, select
from sqlalchemy.orm import Mapped, mapped_column

from app.security.crypto import keys
from app.storage.db import AuditBase, dbs
from app.storage.models import utcnow

logger = logging.getLogger("bioauth.audit")
GENESIS = "0" * 64
_lock = threading.Lock()


class AuditEvent(AuditBase):
    __tablename__ = "audit_events"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    category: Mapped[str] = mapped_column(String(24), index=True)    # AUTH, BIO, SCADA, ADMIN, ...
    event: Mapped[str] = mapped_column(String(48), index=True)
    outcome: Mapped[str] = mapped_column(String(16))                 # success | failure | denied | info
    actor_id: Mapped[int | None] = mapped_column(Integer, index=True)
    target_id: Mapped[int | None] = mapped_column(Integer)
    source_ip: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[str] = mapped_column(Text, default="{}")
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


def _canonical(e: dict) -> bytes:
    return json.dumps(e, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _payload(row: AuditEvent) -> dict:
    ts = row.ts if row.ts.tzinfo else row.ts.replace(tzinfo=timezone.utc)
    return {"seq": row.seq, "ts": ts.isoformat(), "category": row.category, "event": row.event,
            "outcome": row.outcome, "actor_id": row.actor_id, "target_id": row.target_id,
            "source_ip": row.source_ip, "details": row.details}


def _digest(prev_hash: str, payload: dict) -> str:
    return keys.mac("audit-chain", prev_hash.encode() + _canonical(payload))


def record(category: str, event: str, outcome: str, *, actor_id: int | None = None,
           target_id: int | None = None, source_ip: str | None = None, **details) -> int:
    with _lock, dbs.Audit() as db:
        last = db.scalar(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1))
        prev = last.hash if last else GENESIS
        next_seq = (last.seq + 1) if last else 1
        row = AuditEvent(seq=next_seq, ts=utcnow().replace(microsecond=0), category=category,
                         event=event, outcome=outcome, actor_id=actor_id, target_id=target_id,
                         source_ip=source_ip,
                         details=json.dumps(details, sort_keys=True, default=str, ensure_ascii=False),
                         prev_hash=prev, hash="")
        row.hash = _digest(prev, _payload(row))
        db.add(row)
        db.commit()
        logger.info("AUDIT #%s %s/%s %s actor=%s target=%s", next_seq, category, event, outcome,
                    actor_id, target_id)
        return next_seq


def verify() -> dict:
    """Recompute the whole chain. The first remaining row acts as anchor after retention purges."""
    with dbs.Audit() as db:
        rows = db.scalars(select(AuditEvent).order_by(AuditEvent.seq)).all()
    if not rows:
        return {"valid": True, "events": 0, "first_seq": None, "last_seq": None, "broken_at": None}
    prev = rows[0].prev_hash
    expected_seq = rows[0].seq
    for row in rows:
        if row.seq != expected_seq or row.prev_hash != prev or _digest(prev, _payload(row)) != row.hash:
            return {"valid": False, "events": len(rows), "first_seq": rows[0].seq,
                    "last_seq": rows[-1].seq, "broken_at": row.seq}
        prev, expected_seq = row.hash, row.seq + 1
    return {"valid": True, "events": len(rows), "first_seq": rows[0].seq, "last_seq": rows[-1].seq,
            "broken_at": None, "head_hash": prev}


def query(limit: int = 200, category: str | None = None, actor_id: int | None = None,
          outcome: str | None = None, before_seq: int | None = None) -> list[dict]:
    with dbs.Audit() as db:
        stmt = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(min(limit, 1000))
        if category:
            stmt = stmt.where(AuditEvent.category == category)
        if actor_id is not None:
            stmt = stmt.where((AuditEvent.actor_id == actor_id) | (AuditEvent.target_id == actor_id))
        if outcome:
            stmt = stmt.where(AuditEvent.outcome == outcome)
        if before_seq:
            stmt = stmt.where(AuditEvent.seq < before_seq)
        rows = db.scalars(stmt).all()
    out = []
    for r in rows:
        p = _payload(r)
        p["details"] = json.loads(r.details or "{}")
        p["hash"] = r.hash[:16]
        out.append(p)
    return out


def stats() -> dict:
    with dbs.Audit() as db:
        rows = db.execute(select(AuditEvent.category, AuditEvent.outcome, func.count())
                          .group_by(AuditEvent.category, AuditEvent.outcome)).all()
    return {f"{c}:{o}": n for c, o, n in rows}


def purge_older_than(days: int) -> int:
    cutoff = utcnow() - timedelta(days=days)
    with _lock, dbs.Audit() as db:
        n = db.execute(delete(AuditEvent).where(AuditEvent.ts < cutoff)).rowcount or 0
        db.commit()
    return n
