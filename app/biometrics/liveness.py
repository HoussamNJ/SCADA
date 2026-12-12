"""Active face liveness: randomised head-turn challenge (presentation-attack detection).

The server picks the direction at random when issuing the challenge; the client captures
a short burst of frames while the user turns the head. A printed photo or a static screen
cannot produce the requested yaw trajectory, and a pre-recorded video has a 50 % chance
of the wrong direction - combined with the nonce/TTL and the workstation signature this defeats
simple replay. Limits (3D masks, real-time deepfakes) are documented in the report.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field

from app.config import settings
from app.biometrics.face import FaceObservation

ACTIONS = {"turn_left": "Tournez la tête vers votre épaule GAUCHE, gardez la position, puis revenez de face",
           "turn_right": "Tournez la tête vers votre épaule DROITE, gardez la position, puis revenez de face"}


def random_action() -> str:
    return secrets.choice(list(ACTIONS))


@dataclass
class LivenessResult:
    passed: bool
    reason: str
    yaw_series: list[float] = field(default_factory=list)


def evaluate(action: str, observations: list[FaceObservation], distinct_payloads: int) -> LivenessResult:
    yaws = [round(o.yaw, 3) for o in observations]
    if len(observations) < settings.LIVENESS_MIN_FRAMES:
        return LivenessResult(False, "Pas assez d'images exploitables pour la vivacité.", yaws)
    if distinct_payloads < len(observations):
        return LivenessResult(False, "Images identiques : flux statique suspect.", yaws)
    if not any(abs(y) <= settings.LIVENESS_YAW_FRONTAL for y in yaws):
        return LivenessResult(False, "Aucune image de face.", yaws)
    sign = 1 if action == "turn_left" else -1
    # rotation is measured relative to the user's own resting pose (first frames, captured
    # facing the camera): an off-centre webcam gives a constant offset of ~0.05-0.1.
    lim = settings.LIVENESS_YAW_FRONTAL * 1.5
    base = sorted(yaws[:2])[len(yaws[:2]) // 2] if yaws else 0.0
    base = max(-lim, min(lim, base))
    turned = [(y - base) * sign for y in yaws]
    if max(turned) < settings.LIVENESS_YAW_TURN:
        wrong = max(-t for t in turned) >= settings.LIVENESS_YAW_TURN
        return LivenessResult(False, "Rotation dans la mauvaise direction." if wrong
                              else "Rotation de la tête insuffisante.", yaws)
    if max(yaws) - min(yaws) < settings.LIVENESS_YAW_TURN:
        return LivenessResult(False, "Amplitude de mouvement insuffisante.", yaws)
    # temporal structure of a real head turn (frames are in capture order):
    # frontal -> turned the requested way -> back toward frontal, never clearly the other way.
    # A shuffled set of distinct photos with assorted poses does not follow this trajectory.
    if min(turned) <= -settings.LIVENESS_YAW_TURN:
        return LivenessResult(False, "Mouvement incohérent (rotation dans les deux sens).", yaws)
    peak = max(range(len(turned)), key=lambda i: turned[i])
    frontal_before = any(abs(y) <= settings.LIVENESS_YAW_FRONTAL for y in yaws[:peak])
    back_after = any(t <= settings.LIVENESS_YAW_TURN / 2 for t in turned[peak + 1:])
    if not (frontal_before and back_after):
        return LivenessResult(False, "Trajectoire non conforme : face, rotation, puis retour de face attendus.", yaws)
    # one sustained excursion (>= 2 frames): the client captures 6 frames during the turn window
    half = settings.LIVENESS_YAW_TURN / 2
    out = [t > half for t in turned]
    excursions = sum(1 for i, o in enumerate(out) if o and (i == 0 or not out[i - 1]))
    if excursions != 1 or sum(out) < 2:
        return LivenessResult(False, "Trajectoire non conforme : une rotation continue et maintenue est attendue.", yaws)
    return LivenessResult(True, "Mouvement conforme au défi.", yaws)
