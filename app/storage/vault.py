"""Biometric vault: encrypted templates only (never raw images).

* Rows are keyed by the pseudonymous subject_id - no name, no username.
* Template = L2-normalised float32 embedding, AES-256-GCM encrypted with a purpose-bound
  key; AAD = subject_id|modality|model_version so a template cannot be moved to another
  identity or reinterpreted by another model without the GCM tag failing.
* Deletion is a hard delete (+ SQLite secure_delete) -> revocation is effective.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from cryptography.exceptions import InvalidTag
from sqlalchemy import DateTime, Float, Integer, LargeBinary, String, UniqueConstraint, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.errors import AppError, ReplayError
from app.security.crypto import Sealed, keys
from app.storage.db import VaultBase, vault_session
from app.storage.models import utcnow

PURPOSE = "biometric-template"


class TemplateRow(VaultBase):
    __tablename__ = "templates"
    __table_args__ = (UniqueConstraint("subject_id", "modality", name="uq_subject_modality"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject_id: Mapped[str] = mapped_column(String(36), index=True)
    modality: Mapped[str] = mapped_column(String(16))
    model_version: Mapped[str] = mapped_column(String(48))
    dim: Mapped[int] = mapped_column(Integer)
    key_id: Mapped[str] = mapped_column(String(16))
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    quality: Mapped[float] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FingerprintUpload(VaultBase):
    __tablename__ = "fingerprint_uploads"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


@dataclass
class TemplateMeta:
    modality: str
    model_version: str
    dim: int
    quality: float
    samples: int
    created_at: datetime
    updated_at: datetime


def _aad(subject_id: str, modality: str, model_version: str) -> bytes:
    return f"{subject_id}|{modality}|{model_version}".encode()


class BiometricVault:
    @staticmethod
    def _record_fingerprint_upload(db: Session, raw: bytes) -> None:
        now = utcnow()
        digest = keys.mac("fingerprint-upload", raw)
        db.execute(delete(FingerprintUpload).where(FingerprintUpload.expires_at <= now))
        db.add(FingerprintUpload(digest=digest, expires_at=now + timedelta(hours=24)))
        try:
            db.flush()
        except IntegrityError:
            raise ReplayError("Ce fichier d'empreinte a déjà été utilisé. Importez une nouvelle capture.",
                              code="fingerprint_replayed") from None

    def remember_fingerprint_upload(self, raw: bytes) -> None:
        with vault_session() as db:
            self._record_fingerprint_upload(db, raw)

    def expire_fingerprint_uploads(self, now: datetime) -> int:
        with vault_session() as db:
            return db.execute(delete(FingerprintUpload).where(FingerprintUpload.expires_at <= now)).rowcount

    def store(self, subject_id: str, modality: str, model_version: str, vector: np.ndarray,
              quality: float, samples: int, *, fingerprint_upload: bytes | None = None) -> None:
        vec = np.asarray(vector, dtype=np.float32)
        sealed = keys.seal(vec.tobytes(), _aad(subject_id, modality, model_version), PURPOSE)
        with vault_session() as db:
            if fingerprint_upload is not None:
                self._record_fingerprint_upload(db, fingerprint_upload)
            row = db.scalar(select(TemplateRow).where(TemplateRow.subject_id == subject_id,
                                                      TemplateRow.modality == modality))
            if row is None:
                row = TemplateRow(subject_id=subject_id, modality=modality)
                db.add(row)
            row.model_version, row.dim = model_version, int(vec.size)
            row.key_id, row.nonce, row.ciphertext = sealed.key_id, sealed.nonce, sealed.ciphertext
            row.quality, row.samples = float(quality), int(samples)

    def load(self, subject_id: str, modality: str) -> np.ndarray | None:
        with vault_session() as db:
            row = db.scalar(select(TemplateRow).where(TemplateRow.subject_id == subject_id,
                                                      TemplateRow.modality == modality))
            if row is None:
                return None
            return self._decrypt(row)

    @staticmethod
    def _decrypt(row: TemplateRow) -> np.ndarray:
        try:
            raw = keys.open(Sealed(row.key_id, row.nonce, row.ciphertext),
                            _aad(row.subject_id, row.modality, row.model_version), PURPOSE)
        except InvalidTag:
            raise AppError("Intégrité du gabarit compromise (tag GCM invalide).",
                           code="template_integrity", status_code=500)
        return np.frombuffer(raw, dtype=np.float32).copy()

    def all_for_modality(self, modality: str, exclude_subject: str | None = None
                         ) -> list[tuple[str, np.ndarray]]:
        """Used ONLY by the 1:N anti-duplicate check at enrolment."""
        with vault_session() as db:
            rows = db.scalars(select(TemplateRow).where(TemplateRow.modality == modality)).all()
            return [(r.subject_id, self._decrypt(r)) for r in rows if r.subject_id != exclude_subject]

    def metadata(self, subject_id: str) -> list[TemplateMeta]:
        with vault_session() as db:
            rows = db.scalars(select(TemplateRow).where(TemplateRow.subject_id == subject_id)).all()
            return [TemplateMeta(r.modality, r.model_version, r.dim, round(r.quality, 3), r.samples,
                                 r.created_at, r.updated_at) for r in rows]

    def modalities(self, subject_id: str) -> set[str]:
        return {m.modality for m in self.metadata(subject_id)}

    def delete(self, subject_id: str, modality: str | None = None) -> int:
        with vault_session() as db:
            stmt = delete(TemplateRow).where(TemplateRow.subject_id == subject_id)
            if modality:
                stmt = stmt.where(TemplateRow.modality == modality)
            return db.execute(stmt).rowcount or 0


vault = BiometricVault()
