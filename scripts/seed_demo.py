"""Create demo identities (biometric enrolment must still be done live from the admin UI).

    python scripts/seed_demo.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import select  # noqa: E402

from app.main import bootstrap_admin  # noqa: E402
from app.services import enrolment_service  # noqa: E402
from app.services.context import Principal  # noqa: E402
from app.storage.db import dbs  # noqa: E402
from app.storage.models import User  # noqa: E402

DEMO_PASSWORD = "Demo-Passw0rd!2026"
USERS = [("cq.youssef", "Youssef (chef de quart)", "shift_supervisor"),
         ("op.amina", "Amina (opératrice)", "operator"),
         ("audit.salma", "Salma (auditrice / DPO)", "auditor")]

if __name__ == "__main__":
    dbs.create_all()
    bootstrap_admin()
    with dbs.Identity() as db:
        admin = db.scalar(select(User).where(User.role == "security_admin"))
        actor = Principal(admin, "seed", "127.0.0.1")
        for username, name, role in USERS:
            if db.scalar(select(User).where(User.username == username)):
                print(f"= {username} existe déjà")
                continue
            u = enrolment_service.create_user(db, actor, username, name, role, DEMO_PASSWORD, 365)
            u.must_change_password = False
            db.commit()
            if role != "auditor":
                enrolment_service.acknowledge_notice(db, actor, u.id)
            print(f"+ {username:12s} {role:17s} mot de passe : {DEMO_PASSWORD}")
    print("\nÉtape suivante : connectez-vous en secadmin -> Identités -> « Enrôler » chaque opérateur (visage),"
          "\npuis enregistrez ce navigateur comme poste de contrôle.")
