"""Simulated SCADA of a drinking-water treatment plant (didactic values, not process data).

Every command carries a criticality label (table 2.1 of the scoping file). The plant only
executes a command after the API layer has verified RBAC + the step-up proof for that
exact action and parameter set.
"""
from __future__ import annotations

import copy
import random
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from app.core.errors import AppError
from app.decision.policy import Level

STAGES = ["captage", "dégrillage", "coagulation", "décantation", "filtration", "désinfection",
          "distribution"]
BYPASSABLE = ["coagulation", "décantation", "filtration"]
REAGENTS = {"chlore": (0.2, 3.0, "mg/L"), "coagulant": (5.0, 60.0, "mg/L"), "soude": (0.0, 25.0, "mg/L")}
SENSORS = ["chlore_residuel", "ph", "turbidite"]
THRESHOLDS = {"ph_min": (6.0, 7.5), "ph_max": (7.5, 9.5), "turbidite_max": (0.3, 5.0),
              "chlore_min": (0.05, 1.0)}


@dataclass(frozen=True)
class Command:
    action: str
    label: str
    category: str
    level: Level
    why: str
    validate: Callable[[dict], dict]


def _req(params: dict, key: str, kind: type):
    if key not in params:
        raise AppError(f"Paramètre manquant : {key}", code="bad_params")
    v = params[key]
    if kind is bool:
        if not isinstance(v, bool):
            raise AppError(f"{key} doit être un booléen.", code="bad_params")
        return v
    if kind is float:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise AppError(f"{key} doit être numérique.", code="bad_params")
        return float(v)
    if not isinstance(v, str):
        raise AppError(f"{key} invalide.", code="bad_params")
    return v


def _v_none(p: dict) -> dict:
    return {}


def _v_pump(p: dict) -> dict:
    pid, speed = _req(p, "pump_id", str), _req(p, "speed", float)
    if pid not in ("P1", "P2", "P3"):
        raise AppError("Pompe inconnue.", code="bad_params")
    if not 30 <= speed <= 90:
        raise AppError("Vitesse hors plage sûre (30-90 %).", code="bad_params")
    return {"pump_id": pid, "speed": round(speed, 1)}


def _v_threshold(p: dict) -> dict:
    name, value = _req(p, "name", str), _req(p, "value", float)
    if name not in THRESHOLDS:
        raise AppError("Seuil inconnu.", code="bad_params")
    lo, hi = THRESHOLDS[name]
    if not lo <= value <= hi:
        raise AppError(f"Valeur hors bornes [{lo}, {hi}].", code="bad_params")
    return {"name": name, "value": round(value, 2)}


def _v_dosing(p: dict) -> dict:
    reagent, value = _req(p, "reagent", str), _req(p, "value", float)
    if reagent not in REAGENTS:
        raise AppError("Réactif inconnu.", code="bad_params")
    lo, hi, _ = REAGENTS[reagent]
    if not lo <= value <= hi:  # hard engineering limits remain even for authorised users
        raise AppError(f"Consigne hors limites d'ingénierie [{lo}, {hi}].", code="bad_params")
    return {"reagent": reagent, "value": round(value, 2)}


def _v_bool(key: str):
    return lambda p: {key: _req(p, key, bool)}


def _v_bypass(p: dict) -> dict:
    stage, enabled = _req(p, "stage", str), _req(p, "enabled", bool)
    if stage not in BYPASSABLE:
        raise AppError("Étape non contournable.", code="bad_params")
    return {"stage": stage, "enabled": enabled}


def _v_sensor(p: dict) -> dict:
    sensor, enabled = _req(p, "sensor", str), _req(p, "enabled", bool)
    if sensor not in SENSORS:
        raise AppError("Capteur inconnu.", code="bad_params")
    return {"sensor": sensor, "enabled": enabled}


CATALOG: dict[str, Command] = {c.action: c for c in [
    Command("dashboard.read", "Consulter le tableau de bord", "Consultation", Level.READ,
            "Aucun effet physique", _v_none),
    Command("history.export", "Exporter l'historique", "Consultation", Level.READ,
            "Aucun effet physique", _v_none),
    Command("pump.set_speed", "Régler la vitesse d'une pompe", "Réglage simple", Level.LOW,
            "Impact limité et réversible (plage sûre)", _v_pump),
    Command("alarm.set_threshold", "Modifier un seuil d'alarme qualité", "Seuils", Level.HIGH,
            "Peut masquer un dépassement réel", _v_threshold),
    Command("dosing.set_setpoint", "Modifier la consigne de dosage d'un réactif", "Dosage chimique",
            Level.CRITICAL, "Rend l'eau toxique/corrosive ou supprime la désinfection", _v_dosing),
    Command("disinfection.set", "Activer / arrêter la désinfection", "Désinfection", Level.CRITICAL,
            "Laisse passer des pathogènes vers le réseau", _v_bool("enabled")),
    Command("bypass.set", "Activer un mode bypass", "Contournement", Level.CRITICAL,
            "De l'eau non traitée part en distribution", _v_bypass),
    Command("distribution.set", "Ouvrir / fermer la mise en distribution", "Distribution",
            Level.CRITICAL, "Envoie vers la ville une eau hors normes", _v_bool("open")),
    Command("sensor.set_enabled", "Activer / désactiver un capteur", "Surveillance", Level.CRITICAL,
            "Rend le système aveugle au danger", _v_sensor),
]}


def get_command(action: str) -> Command:
    cmd = CATALOG.get(action)
    if not cmd:
        raise AppError("Commande SCADA inconnue.", code="unknown_command", status_code=404)
    return cmd


class Plant:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.state: dict[str, Any] = {
            "dosing": {"chlore": 1.0, "coagulant": 25.0, "soude": 8.0},
            "disinfection_enabled": True,
            "bypass": {s: False for s in BYPASSABLE},
            "distribution_open": True,
            "pumps": {"P1": 60.0, "P2": 55.0, "P3": 0.0},
            "sensors_enabled": {s: True for s in SENSORS},
            "thresholds": {"ph_min": 6.5, "ph_max": 8.5, "turbidite_max": 1.0, "chlore_min": 0.2},
        }
        self.history: deque = deque(maxlen=500)
        self.last_command: dict | None = None
        self._tick()

    def _measures(self) -> dict:
        s = self.state
        chlore = s["dosing"]["chlore"] * (0.45 if s["disinfection_enabled"] else 0.0)
        ph = 6.9 + 0.08 * s["dosing"]["soude"] - 0.004 * s["dosing"]["coagulant"]
        turb = 0.25 + (2.5 if s["bypass"]["filtration"] else 0) + (1.2 if s["bypass"]["décantation"] else 0) \
            + (0.8 if s["bypass"]["coagulation"] else 0) + max(0, (20 - s["dosing"]["coagulant"]) * 0.03)
        noise = lambda v, r: round(v + random.uniform(-r, r), 3)  # noqa: E731
        m = {"chlore_residuel": noise(chlore, 0.03), "ph": noise(ph, 0.03), "turbidite": noise(turb, 0.03),
             "debit_m3h": round(sum(s["pumps"].values()) * 12 * (1 if s["distribution_open"] else 0), 1)}
        return {k: (v if s["sensors_enabled"].get(k, True) else None) for k, v in m.items()}

    def _alarms(self, m: dict) -> list[dict]:
        t, s, out = self.state["thresholds"], self.state, []
        if m["ph"] is not None and not t["ph_min"] <= m["ph"] <= t["ph_max"]:
            out.append({"level": "high", "msg": f"pH hors plage ({m['ph']})"})
        if m["turbidite"] is not None and m["turbidite"] > t["turbidite_max"]:
            out.append({"level": "high", "msg": f"Turbidité élevée ({m['turbidite']} NTU)"})
        if m["chlore_residuel"] is not None and m["chlore_residuel"] < t["chlore_min"]:
            out.append({"level": "critical", "msg": "Chlore résiduel insuffisant"})
        for name, en in s["sensors_enabled"].items():
            if not en:
                out.append({"level": "critical", "msg": f"Capteur {name} désactivé"})
        if not s["disinfection_enabled"]:
            out.append({"level": "critical", "msg": "Désinfection arrêtée"})
        for st, on in s["bypass"].items():
            if on:
                out.append({"level": "critical", "msg": f"Bypass actif : {st}"})
        return out

    def _tick(self) -> dict:
        m = self._measures()
        self.history.append({"ts": int(time.time()), **m})
        return m

    def snapshot(self) -> dict:
        with self._lock:
            m = self._tick()
            return {"state": copy.deepcopy(self.state), "measures": m, "alarms": self._alarms(m),
                    "stages": STAGES, "last_command": self.last_command, "ts": int(time.time())}

    def export_history(self) -> list[dict]:
        with self._lock:
            return list(self.history)

    def execute(self, action: str, params: dict, actor: str) -> dict:
        with self._lock:
            s = self.state
            before = copy.deepcopy(s)
            if action == "pump.set_speed":
                s["pumps"][params["pump_id"]] = params["speed"]
            elif action == "alarm.set_threshold":
                s["thresholds"][params["name"]] = params["value"]
            elif action == "dosing.set_setpoint":
                s["dosing"][params["reagent"]] = params["value"]
            elif action == "disinfection.set":
                s["disinfection_enabled"] = params["enabled"]
            elif action == "bypass.set":
                s["bypass"][params["stage"]] = params["enabled"]
            elif action == "distribution.set":
                s["distribution_open"] = params["open"]
            elif action == "sensor.set_enabled":
                s["sensors_enabled"][params["sensor"]] = params["enabled"]
            else:
                raise AppError("Commande non exécutable.", code="unknown_command")
            self.last_command = {"action": action, "params": params, "actor": actor, "ts": int(time.time())}
            return {"before": _diff(before, s)[0], "after": _diff(before, s)[1]}


def _diff(a: dict, b: dict) -> tuple[dict, dict]:
    da, db = {}, {}
    for k in b:
        if a.get(k) != b.get(k):
            if isinstance(b[k], dict):
                sa, sb = _diff(a[k], b[k])
                da[k], db[k] = sa, sb
            else:
                da[k], db[k] = a.get(k), b[k]
    return da, db


plant = Plant()
