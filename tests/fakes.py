"""Deterministic stand-ins for the biometric engines so that the API / security chain can be
tested without a camera. Identity is encoded in the synthetic sample itself."""
import base64

import cv2
import numpy as np

from app.biometrics.face import FaceObservation, l2n
from app.core.errors import AcquisitionError

FACE = {i: l2n(np.random.default_rng(100 + i).standard_normal(128)) for i in range(1, 6)}


def frame(person: int, yaw: float = 0.0, salt: int = 0, cropped: bool = False) -> str:
    """Identity in blue, yaw in green, salt (distinct payloads) in red; red=250 flags a cut-off face."""
    img = np.full((120, 160, 3), (person * 40, int(128 + yaw * 200), 250 if cropped else 40 + salt * 12), np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 100])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


def liveness_burst(person: int, action: str) -> list[str]:
    sign = 1 if action == "turn_left" else -1
    yaws = [0, 0, 0.1 * sign, 0.25 * sign, 0.3 * sign, 0.2 * sign, 0, 0]
    return [frame(person, y, i) for i, y in enumerate(yaws)]


def fake_face_analyse(img, strict=True):
    b, g, r = (int(v) for v in img[60, 80])
    person = int(round(b / 40))
    if person == 0:
        raise AcquisitionError("Aucun visage détecté", code="no_face")
    return FaceObservation(FACE[person], (g - 128) / 200, 0.9, {"issues": ["face_cropped"] if r >= 245 else []})

