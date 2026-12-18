"""Multimodal score-level fusion: face (cosine similarity) + fingerprint (validated matches).

The two matchers produce scores on unrelated scales: a cosine similarity in [-1, 1] for the
face, an integer count of geometrically consistent RootSIFT matches for the fingerprint.
Each score is first mapped to [0, 1] by min-max normalisation with clipping, using bounds
estimated on a calibration set (``scripts/evaluate_fusion.py``). The fused score is then a
weighted sum (ISO/IEC TR 24722, score-level fusion):

    S = w * norm(face) + (1 - w) * norm(fingerprint)

The same functions are used by the API and by the evaluation script, so the figures of the
evaluation describe exactly the rule that runs in production.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.config import settings


@dataclass(frozen=True)
class FusionParams:
    face_lo: float
    face_hi: float
    fp_lo: float
    fp_hi: float
    w_face: float

    @classmethod
    def from_settings(cls) -> "FusionParams":
        return cls(settings.FUSION_FACE_LO, settings.FUSION_FACE_HI, settings.FUSION_FP_LO,
                   settings.FUSION_FP_HI, settings.FUSION_W_FACE)


def minmax(value: float, lo: float, hi: float) -> float:
    if hi <= lo:
        raise ValueError("invalid normalisation bounds")
    return min(1.0, max(0.0, (float(value) - lo) / (hi - lo)))


def normalise_face(score: float, p: FusionParams) -> float:
    return minmax(score, p.face_lo, p.face_hi)


def normalise_fingerprint(matches: float, p: FusionParams) -> float:
    return minmax(matches, p.fp_lo, p.fp_hi)


def fuse(face_score: float, fp_matches: float, p: FusionParams | None = None) -> float:
    """Weighted sum of the normalised scores, in [0, 1]."""
    p = p or FusionParams.from_settings()
    return p.w_face * normalise_face(face_score, p) + (1.0 - p.w_face) * normalise_fingerprint(fp_matches, p)
