"""SCADA-BioAuth - face-biometric step-up authentication for a water-treatment SCADA."""
from __future__ import annotations

import logging
import secrets
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.routers import admin, audit as audit_router, auth, privacy, scada, stepup
from app.biometrics.face import face_engine
from app.config import BASE_DIR, settings
from app.core.errors import AppError
from app.security import passwords
from app.security.rbac import Role
from app.storage import audit
from app.storage.db import dbs
from app.storage.models import User, UserStatus

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("bioauth")


def bootstrap_admin() -> None:
    with dbs.Identity() as db:
        if db.scalar(select(User).where(User.role == Role.SECURITY_ADMIN.value)):
            return
        pwd = settings.BOOTSTRAP_ADMIN_PASSWORD or (secrets.token_urlsafe(12) + "-A1")
        db.add(User(username=settings.BOOTSTRAP_ADMIN_USERNAME, display_name="Administrateur sécurité",
                    role=Role.SECURITY_ADMIN.value, status=UserStatus.ACTIVE,
                    password_hash=passwords.hash_password(pwd), must_change_password=True))
        db.commit()
    audit.record("ADMIN", "BOOTSTRAP_ADMIN_CREATED", "info", username=settings.BOOTSTRAP_ADMIN_USERNAME)
    if not settings.BOOTSTRAP_ADMIN_PASSWORD:
        banner = "=" * 70
        print(f"\n{banner}\n  Compte administrateur initial : {settings.BOOTSTRAP_ADMIN_USERNAME}\n"
              f"  Mot de passe (affiché UNE seule fois, à changer) : {pwd}\n{banner}\n", flush=True)


@asynccontextmanager
async def lifespan(_: FastAPI):
    dbs.create_all()
    bootstrap_admin()
    from app.services.lifecycle_service import run_retention
    with dbs.Identity() as db:
        run_retention(db)
    logger.info("Models: face=%s", face_engine.available)
    yield


app = FastAPI(title="SCADA-BioAuth API",
              description="Authentification biométrique faciale (1:1, multi-images, vivacité) et adaptative "
                          "pour les commandes sensibles d'un SCADA de station de traitement d'eau.",
              version="1.0.0", lifespan=lifespan,
              docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > settings.MAX_BODY_BYTES:
            return JSONResponse({"error": "payload_too_large", "message": "Requête trop volumineuse."}, 413)
        rid = uuid.uuid4().hex[:12]
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if request.url.path.startswith("/api/docs"):
            pass  # swagger UI loads its own CDN assets
        else:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                "style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'")
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response


app.add_middleware(SecurityHeaders)


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError):
    return JSONResponse({"error": exc.code, "message": exc.message, "details": exc.details},
                        status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_handler(_: Request, exc: RequestValidationError):
    errs = [{"field": ".".join(str(x) for x in e["loc"][1:]), "msg": e["msg"]} for e in exc.errors()]
    return JSONResponse({"error": "validation_error", "message": "Requête invalide.", "details": errs}, 422)


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception):
    logger.exception("Unhandled error: %s", exc)
    return JSONResponse({"error": "internal_error", "message": "Erreur interne."}, 500)


for r in (auth.router, stepup.router, scada.router, admin.router, audit_router.router, privacy.router):
    app.include_router(r)


@app.get("/api/health", tags=["0. Système"])
def health():
    return {"status": "ok", "version": app.version,
            "engines": {"face": face_engine.available},
            "workstation_signature_required": settings.REQUIRE_WORKSTATION_SIGNATURE}


app.mount("/ui", StaticFiles(directory=str(BASE_DIR / "frontend"), html=True), name="ui")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/ui/index.html")
