"""Three physically separated databases (strict separation of concerns / data):

* identity.db : who the users are, roles, sessions, workstations, challenges.
* vault.db    : encrypted biometric templates, keyed ONLY by a pseudonymous subject_id.
                A dump of the vault alone reveals neither names nor usable templates.
* audit.db    : append-only, HMAC hash-chained audit trail.
"""
from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class IdentityBase(DeclarativeBase):
    pass


class VaultBase(DeclarativeBase):
    pass


class AuditBase(DeclarativeBase):
    pass


def _make_engine(url: str) -> Engine:
    kwargs = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}
    eng = create_engine(url, pool_pre_ping=True, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _pragma(dbapi_conn, _):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA secure_delete=ON")  # overwrite deleted template pages
            cur.close()
    return eng


class Databases:
    def __init__(self) -> None:
        self.configure()

    def configure(self, identity_url: str | None = None, vault_url: str | None = None,
                  audit_url: str | None = None) -> None:
        self.identity_engine = _make_engine(identity_url or settings.db_url("identity"))
        self.vault_engine = _make_engine(vault_url or settings.db_url("vault"))
        self.audit_engine = _make_engine(audit_url or settings.db_url("audit"))
        self.Identity = sessionmaker(bind=self.identity_engine, expire_on_commit=False)
        self.Vault = sessionmaker(bind=self.vault_engine, expire_on_commit=False)
        self.Audit = sessionmaker(bind=self.audit_engine, expire_on_commit=False)

    def create_all(self) -> None:
        from app.storage import audit, models, vault  # noqa: F401  (register tables)
        IdentityBase.metadata.create_all(self.identity_engine)
        VaultBase.metadata.create_all(self.vault_engine)
        AuditBase.metadata.create_all(self.audit_engine)


dbs = Databases()


def get_identity_db():
    db: Session = dbs.Identity()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def vault_session():
    db: Session = dbs.Vault()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
