"""In-memory comparison of fingerprint scans for the simulator."""

import struct

import cv2
import numpy as np

from app.core.errors import AcquisitionError

MODALITY = "fingerprint"
MODEL_VERSION = "fingerprint-rootsift-v1"
MIN_MATCHES = 15
MAX_FEATURES = 1500
FEATURE_WIDTH = 130  # x, y and the 128 RootSIFT components


def _dimensions(raw: bytes) -> tuple[int, int]:
    if len(raw) >= 24 and raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
        return struct.unpack_from(">II", raw, 16)
    if len(raw) >= 26 and raw.startswith(b"BM"):
        header_size = struct.unpack_from("<I", raw, 14)[0]
        if header_size == 12:
            return struct.unpack_from("<HH", raw, 18)
        if header_size >= 40:
            width, height = struct.unpack_from("<ii", raw, 18)
            return width, abs(height)
    raise AcquisitionError("Importez un scan d'empreinte au format PNG ou BMP.", code="fingerprint_format")


def extract(raw: bytes) -> np.ndarray:
    width, height = _dimensions(raw)
    if not 64 <= min(width, height) <= max(width, height) <= 2000:
        raise AcquisitionError("Le scan doit mesurer entre 64 et 2 000 pixels par côté.",
                               code="fingerprint_size")
    try:
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
    except cv2.error:
        image = None
    if image is None:
        raise AcquisitionError("Le scan d'empreinte est illisible.", code="fingerprint_format")
    if cv2.Laplacian(image, cv2.CV_64F).var() < 100:
        raise AcquisitionError("Le scan est trop flou ou trop uniforme.", code="fingerprint_quality")

    enhanced = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(image)
    pixels = enhanced.astype(np.float32)
    local_mean = cv2.blur(pixels, (15, 15))
    local_variance = cv2.blur(pixels * pixels, (15, 15)) - local_mean * local_mean
    mask = (local_variance > 0.3 * local_variance.mean()).astype(np.uint8) * 255
    mask = cv2.erode(mask, np.ones((9, 9), np.uint8))
    if cv2.countNonZero(mask) < 20_000:
        raise AcquisitionError("La zone visible de l'empreinte est trop petite.", code="fingerprint_quality")
    detector = cv2.SIFT_create(nfeatures=MAX_FEATURES)
    keypoints, descriptors = detector.detectAndCompute(enhanced, mask)
    if descriptors is None or len(keypoints) < 30:
        raise AcquisitionError("Trop peu de détails sur le scan. Importez une empreinte nette et entière.",
                               code="fingerprint_quality")
    points = np.array([point.pt for point in keypoints], dtype=np.float32)
    rootsift = np.sqrt(descriptors / np.maximum(descriptors.sum(axis=1, keepdims=True), 1e-7))
    return np.column_stack((points, rootsift))


def _nearest(matcher, query: np.ndarray, reference: np.ndarray) -> dict[int, int]:
    return {first.queryIdx: first.trainIdx for first, second in matcher.knnMatch(query, reference, k=2)
            if first.distance < 0.85 * second.distance}


def count_matches(reference: np.ndarray, sample: np.ndarray) -> int:
    enrolled = reference.reshape(-1, FEATURE_WIDTH)
    if min(len(enrolled), len(sample)) < 2:
        return 0
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    enrolled_descriptors = np.ascontiguousarray(enrolled[:, 2:])
    sample_descriptors = np.ascontiguousarray(sample[:, 2:])
    forward = _nearest(matcher, enrolled_descriptors, sample_descriptors)
    reverse = _nearest(matcher, sample_descriptors, enrolled_descriptors)
    pairs = [(i, j) for i, j in forward.items() if reverse.get(j) == i]
    if len(pairs) < 4:
        return 0
    source, target = np.asarray(pairs).T
    _, inliers = cv2.estimateAffinePartial2D(enrolled[source, :2], sample[target, :2],
                                             method=cv2.RANSAC, ransacReprojThreshold=8.0)
    return int(inliers.sum()) if inliers is not None else 0
