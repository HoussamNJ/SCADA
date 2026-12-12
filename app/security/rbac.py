"""Role-Based Access Control with separation of duties.

* security_admin manages identities and enrolment but can NOT operate the plant
  nor read / alter the audit trail.
* auditor reads and verifies the audit trail but can NOT change anything.
* operators act on the plant within their clearance level.
"""
from enum import Enum


class Role(str, Enum):
    OPERATOR = "operator"
    SHIFT_SUPERVISOR = "shift_supervisor"
    SECURITY_ADMIN = "security_admin"
    AUDITOR = "auditor"


ROLE_LABELS = {
    Role.OPERATOR: "Opérateur",
    Role.SHIFT_SUPERVISOR: "Chef de quart",
    Role.SECURITY_ADMIN: "Administrateur sécurité",
    Role.AUDITOR: "Auditeur / DPO",
}

ROLE_PERMISSIONS: dict[Role, frozenset[str]] = {
    Role.OPERATOR: frozenset({"scada:read", "scada:low", "scada:high", "self:read"}),
    Role.SHIFT_SUPERVISOR: frozenset({"scada:read", "scada:low", "scada:high", "scada:critical",
                                      "self:read"}),
    Role.SECURITY_ADMIN: frozenset({"users:manage", "bio:enrol", "bio:revoke", "workstations:manage",
                                    "retention:run", "self:read"}),
    Role.AUDITOR: frozenset({"audit:read", "audit:verify", "users:read", "scada:read", "self:read"}),
}

# Roles that interact with the plant and therefore must be biometrically enrolled.
BIOMETRIC_ROLES = {Role.OPERATOR, Role.SHIFT_SUPERVISOR}


def has_permission(role: str, permission: str) -> bool:
    try:
        return permission in ROLE_PERMISSIONS[Role(role)]
    except ValueError:
        return False


def permissions_of(role: str) -> list[str]:
    try:
        return sorted(ROLE_PERMISSIONS[Role(role)])
    except ValueError:
        return []
