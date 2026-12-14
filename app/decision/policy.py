"""Adaptive (risk-based) authentication policy - 'the authentication level follows the risk'.

Escalation with the risk of the command:

    READ      : password session
    LOW       : password + workstation key + face or fingerprint match   | alt: TOTP
    HIGH      : password + workstation key + face match WITH liveness    | degraded: TOTP, with optional fingerprint
    CRITICAL  : password + workstation key + face WITH liveness at the strict
                threshold + TOTP (personal possession factor)             | no degraded mode

CRITICAL commands always require the face: the purpose of the system is imputability
(which PERSON acted), which a TOTP alone cannot provide.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.config import settings


class Level(str, Enum):
    READ = "READ"
    LOW = "LOW"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


LEVEL_PERMISSION = {Level.READ: "scada:read", Level.LOW: "scada:low", Level.HIGH: "scada:high",
                    Level.CRITICAL: "scada:critical"}

REQUIREMENTS_TEXT = {
    Level.READ: "Mot de passe",
    Level.LOW: "Mot de passe + poste + visage ou empreinte digitale (TOTP possible)",
    Level.HIGH: "Mot de passe + poste + visage avec vivacité (empreinte + TOTP ou TOTP en mode dégradé)",
    Level.CRITICAL: "Mot de passe + poste + visage avec vivacité (seuil renforcé) + code TOTP",
}


@dataclass
class PolicyDecision:
    granted: bool
    degraded: bool
    amr: list[str]
    reason: str


def otp_required(level: Level) -> bool:
    return level == Level.CRITICAL


def evaluate(level: Level, factors: set[str], *, fingerprint_selected: bool = False) -> PolicyDecision:
    amr = sorted(factors)
    if "pwd" not in factors:
        return PolicyDecision(False, False, amr, "Session par mot de passe requise.")
    if level == Level.READ:
        return PolicyDecision(True, False, amr, "Consultation autorisée.")
    if settings.REQUIRE_WORKSTATION_SIGNATURE and "device" not in factors:
        return PolicyDecision(False, False, amr, "Commande refusée : poste de contrôle non authentifié.")

    if fingerprint_selected and level in {Level.LOW, Level.HIGH}:
        if "fingerprint" not in factors:
            return PolicyDecision(False, False, amr, "Empreinte digitale non reconnue.")
        if level == Level.LOW:
            return PolicyDecision(True, False, amr, "Niveau LOW satisfait par empreinte digitale.")
        if "otp" in factors:
            return PolicyDecision(True, True, amr, "Niveau HIGH en MODE DÉGRADÉ (empreinte digitale et TOTP).")
        return PolicyDecision(False, False, amr, "Le code TOTP est requis avec l'empreinte digitale en HIGH.")

    if level == Level.LOW:
        if "face" in factors:
            return PolicyDecision(True, False, amr, "Niveau LOW satisfait.")
        if "otp" in factors:
            return PolicyDecision(True, False, amr, "Niveau LOW satisfait par TOTP (méthode alternative).")
        return PolicyDecision(False, False, amr, "Visage non reconnu et aucun TOTP valide.")

    if level == Level.HIGH:
        if "face_live" in factors:
            return PolicyDecision(True, False, amr, "Niveau HIGH satisfait.")
        if "otp" in factors:
            return PolicyDecision(True, True, amr, "Niveau HIGH en MODE DÉGRADÉ (TOTP).")
        return PolicyDecision(False, False, amr, "Visage reconnu avec vivacité requis.")

    # CRITICAL
    if {"face_strict_live", "otp"} <= factors:
        return PolicyDecision(True, False, amr, "Niveau CRITICAL satisfait (visage vivant + TOTP).")
    if "face_strict_live" not in factors:
        return PolicyDecision(False, False, amr, "Commande critique : visage vivant au seuil renforcé requis.")
    return PolicyDecision(False, False, amr, "Commande critique : code TOTP requis en plus du visage.")
