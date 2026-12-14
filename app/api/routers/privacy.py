from fastapi import APIRouter, Depends

from app.api.deps import current_principal
from app.api.routers.auth import profile
from app.config import settings
from app.services.context import Principal
from app.storage import audit
from app.storage.vault import vault

router = APIRouter(prefix="/api/privacy", tags=["6. Vie privée (loi 09-08)"])

NOTICE = {
    "version": settings.PRIVACY_NOTICE_VERSION,
    "controller": "Station de traitement d'eau potable (exploitant) - prototype pédagogique ENSET",
    "purpose": "Contrôle d'accès aux commandes sensibles du SCADA de la salle de contrôle : garantir que "
               "chaque commande critique est exécutée par l'opérateur habilité lui-même (imputabilité).",
    "legal_basis": "Loi 09-08 (données sensibles) - autorisation préalable CNDP (délibération 478-2013, "
                   "contrôle d'accès à une installation sensible) - loi 05-20 (infrastructure d'importance vitale).",
    "cndp_authorisation": settings.CNDP_AUTHORISATION_REF,
    "data": ["Identité professionnelle (identifiant, nom, rôle, habilitation)",
             "Gabarit biométrique facial chiffré (vecteur 128-d) - aucune image conservée",
             "Gabarit d’empreinte digitale chiffré (points et descripteurs), uniquement pour cette méthode",
             "Journal d'audit (horodatage, action, décision, scores de comparaison)"],
    "not_collected": ["Voix / enregistrements audio", "Données de localisation", "Données hors service"],
    "mode": "Authentification 1:1 uniquement ; recherche 1:N limitée au contrôle anti-doublon à l'enrôlement.",
    "retention": {"biometric_templates": "Durée de l'habilitation ; destruction immédiate à la révocation",
                  "raw_samples": "Images du visage et scans d’empreinte traités en mémoire, sans conservation",
                  "fingerprint_replay": "Code HMAC du fichier conservé 24 h pour refuser un fichier réutilisé",
                  "audit_log": f"{settings.AUDIT_RETENTION_DAYS} jours",
                  "challenges": f"{settings.CHALLENGE_RETENTION_HOURS} heures"},
    "recipients": "Administrateur sécurité (gestion), auditeur/DPO (journaux). Aucun transfert hors site.",
    "rights": "Droits d'accès, de rectification et d'opposition (art. 7 à 9 loi 09-08) auprès du DPO ; "
              "alternative non biométrique (TOTP) disponible en cas d'impossibilité d'utiliser la biométrie.",
    "security": "AES-256-GCM, TLS, RBAC, journaux chaînés HMAC, séparation identité / gabarits / audit.",
}


@router.get("/notice")
def notice():
    return NOTICE


@router.get("/me")
def my_data(p: Principal = Depends(current_principal)):
    """Right of access: everything held about the requester (templates as metadata only)."""
    return {"identity": profile(p.user),
            "templates": [m.__dict__ for m in vault.metadata(p.user.subject_id)],
            "recent_events": audit.query(50, actor_id=p.id)}
