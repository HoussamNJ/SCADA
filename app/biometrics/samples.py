"""Decoding of raw samples received from the acquisition front-end.

Raw images live only in memory for the duration of a request: they are decoded,
quality-checked, turned into a descriptor and dropped. Nothing here touches the disk.
"""
from __future__ import annotations

import base64
import binascii
import hashlib

import cv2
import numpy as np

from app.core.errors import AcquisitionError


def b64_to_bytes(data: str, max_bytes: int, what: str) -> bytes:
    if not data:
        raise AcquisitionError(f"Échantillon {what} manquant.", code="missing_sample")
    if "," in data[:100]:
        data = data.split(",", 1)[1]
    if len(data) * 3 // 4 > max_bytes:
        raise AcquisitionError(f"Échantillon {what} trop volumineux.", code="sample_too_large")
    try:
        return base64.b64decode(data, validate=False)
    except (binascii.Error, ValueError):
        raise AcquisitionError(f"Encodage base64 invalide ({what}).", code="bad_encoding")


def decode_image(raw: bytes) -> np.ndarray:
    if not (raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n"):
        raise AcquisitionError("Format d'image non supporté (JPEG/PNG).", code="bad_image")
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise AcquisitionError("Image illisible ou corrompue.", code="bad_image")
    h, w = img.shape[:2]
    if max(h, w) > 1280:  # bound CPU cost
        s = 1280 / max(h, w)
        img = cv2.resize(img, (int(w * s), int(h * s)))
    return img


def digest_samples(frames_b64: list[str]) -> str:
    """SHA-256 over the exact image payloads, signed by the workstation key."""
    h = hashlib.sha256()
    for f in frames_b64:
        h.update(hashlib.sha256(f.encode()).digest())
    return h.hexdigest()
