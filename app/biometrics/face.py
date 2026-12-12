"""Face modality: YuNet detector + SFace (MobileFaceNet-like, 128-d) embedder - OpenCV DNN.

Pipeline: decode -> detect (exactly one face) -> quality control (size, sharpness,
exposure, detector confidence) -> 5-point alignment -> 128-d embedding -> L2 norm.
Comparison: cosine similarity in [-1, 1].
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

import cv2
import numpy as np

from app.config import settings
from app.core.errors import AcquisitionError, DegradedServiceError

MODEL_VERSION = "sface-2021dec+yunet-2023mar"


@dataclass
class FaceObservation:
    embedding: np.ndarray
    yaw: float              # nose offset / inter-ocular distance (+ = subject's left)
    quality: float          # 0..1
    metrics: dict = field(default_factory=dict)


def l2n(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


QUALITY_MESSAGES = {
    "face_cropped": "Visage partiellement hors champ : centrez votre visage entier dans l'ovale.",
    "face_too_small": "Visage trop petit : rapprochez-vous de la caméra.",
    "face_blurry": "Image floue : restez immobile un instant.",
    "face_exposure": "Éclairage inadapté (trop sombre ou surexposé).",
}


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(l2n(a), l2n(b)))


class FaceEngine:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._det = None
        self._rec = None

    def _load(self) -> None:
        if self._det is None:
            d, r = settings.MODELS_DIR / "yunet.onnx", settings.MODELS_DIR / "sface.onnx"
            if not d.exists() or not r.exists():
                raise DegradedServiceError("Modèles visage absents (python scripts/download_models.py).",
                                           code="face_model_missing")
            self._det = cv2.FaceDetectorYN.create(str(d), "", (320, 320), settings.FACE_DETECT_SCORE,
                                                  0.3, 5000)
            self._rec = cv2.FaceRecognizerSF.create(str(r), "")

    @property
    def available(self) -> bool:
        return (settings.MODELS_DIR / "yunet.onnx").exists() and (settings.MODELS_DIR / "sface.onnx").exists()

    def detect(self, img: np.ndarray) -> np.ndarray:
        with self._lock:
            self._load()
            h, w = img.shape[:2]
            self._det.setInputSize((w, h))
            _, faces = self._det.detect(img)
        return np.zeros((0, 15), np.float32) if faces is None else faces

    def analyse(self, img: np.ndarray, strict: bool = True, pick_central: bool = False) -> FaceObservation:
        """pick_central=True is used ONLY by the offline evaluation (LFW images contain
        background faces); the live system always requires exactly one face."""
        faces = self.detect(img)
        if len(faces) == 0:
            raise AcquisitionError("Aucun visage détecté : placez-vous face à la caméra, "
                                   "retirez masque / visière si possible.", code="no_face")
        if len(faces) > 1 and pick_central:
            cx, cy = img.shape[1] / 2, img.shape[0] / 2
            d = [(f[0] + f[2] / 2 - cx) ** 2 + (f[1] + f[3] / 2 - cy) ** 2 for f in faces]
            faces = faces[[int(np.argmin(d))]]
        if len(faces) > 1:
            # one person per authentication: avoids a third party presenting their face
            raise AcquisitionError(f"{len(faces)} visages détectés : une seule personne doit être "
                                   "devant le poste.", code="multiple_faces")
        f = faces[0]
        x, y, w, h = (int(v) for v in f[:4])
        size = min(w, h)
        x0, y0 = max(0, x), max(0, y)
        crop = img[y0:y0 + max(h, 1), x0:x0 + max(w, 1)]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.size else np.zeros((1, 1), np.uint8)
        sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        bright = float(gray.mean())
        det = float(f[14])
        metrics = {"face_px": size, "sharpness": round(sharp, 1), "brightness": round(bright, 1),
                   "det_score": round(det, 3)}
        H, W = img.shape[:2]
        issues = []
        # whole face in the image. The detector re-fits its box to the visible part, so the
        # landmarks are also checked: forehead above the eye line, chin below the mouth and
        # both cheeks must fit in the image (margins in inter-ocular distances).
        lm = f[4:14].reshape(5, 2)              # right eye, left eye, nose, mouth R, mouth L
        iod_ = float(np.linalg.norm(lm[1] - lm[0])) or 1.0
        eye_y, mouth_y = float(lm[:2, 1].mean()), float(lm[3:, 1].mean())
        if (x < 0 or y < 0 or x + w > W or y + h > H
                or eye_y < 0.7 * iod_ or mouth_y + 0.5 * iod_ > H
                or lm[:, 0].min() < 0.4 * iod_ or lm[:, 0].max() + 0.4 * iod_ > W):
            issues.append("face_cropped")       # part of the face is outside the image
        if size < settings.FACE_MIN_SIZE_PX:
            issues.append("face_too_small")
        if sharp < settings.FACE_MIN_SHARPNESS:
            issues.append("face_blurry")
        if not 35 <= bright <= 225:
            issues.append("face_exposure")
        metrics["issues"] = issues
        if strict and issues:
            raise AcquisitionError(QUALITY_MESSAGES[issues[0]], code=issues[0], details=metrics)
        with self._lock:
            aligned = self._rec.alignCrop(img, f)
            feat = self._rec.feature(aligned)
        re_, le_, nose = np.array(f[4:6]), np.array(f[6:8]), np.array(f[8:10])
        iod = float(np.linalg.norm(le_ - re_)) or 1.0
        yaw = float((nose[0] - (re_[0] + le_[0]) / 2) / iod)
        if settings.LIVENESS_INVERT_YAW:
            yaw = -yaw
        quality = float(np.clip(0.4 * det + 0.3 * min(1, size / 160) + 0.3 * min(1, sharp / 150), 0, 1))
        metrics["yaw"] = round(yaw, 3)
        return FaceObservation(l2n(feat), yaw, quality, metrics)


face_engine = FaceEngine()
