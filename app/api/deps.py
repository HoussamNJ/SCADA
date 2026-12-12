from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.core.errors import AuthenticationError, AuthorizationError, RateLimitError
from app.security.rbac import has_permission
from app.services import auth_service
from app.services.context import Principal
from app.storage import audit
from app.storage.db import get_identity_db

bearer = HTTPBearer(auto_error=False)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def current_principal(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                      db: Session = Depends(get_identity_db)) -> Principal:
    if creds is None:
        raise AuthenticationError("Authentification requise.", code="no_token")
    return auth_service.resolve_session(db, creds.credentials, client_ip(request))


def active_principal(p: Principal = Depends(current_principal)) -> Principal:
    """Blocks every privileged action until the initial password has been changed."""
    if p.user.must_change_password:
        raise AuthorizationError("Changez d'abord votre mot de passe initial.", code="password_change_required")
    return p


def require(permission: str):
    def dep(p: Principal = Depends(active_principal)) -> Principal:
        if not has_permission(p.role, permission):
            audit.record("ACCESS", "PERMISSION_DENIED", "denied", actor_id=p.id, source_ip=p.ip,
                         permission=permission, role=p.role)
            raise AuthorizationError("Accès refusé : privilège insuffisant pour votre rôle.")
        return p
    return dep


class SlidingWindowLimiter:
    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                raise RateLimitError("Trop de tentatives, patientez une minute.")
            q.append(now)


login_limiter = SlidingWindowLimiter(settings.LOGIN_RATE_PER_MINUTE)
