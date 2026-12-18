"""Central configuration (12-factor: every value can be overridden by env / .env)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "SCADA-BioAuth"
    APP_ENV: str = "dev"  # dev | test | prod

    # ---- Storage: three physically separated databases ------------------------
    DATA_DIR: Path = BASE_DIR / "data"
    IDENTITY_DB_URL: str = ""  # default: sqlite in DATA_DIR
    VAULT_DB_URL: str = ""
    AUDIT_DB_URL: str = ""
    MODELS_DIR: Path = BASE_DIR / "models"

    # ---- Key management --------------------------------------------------------
    # Master key (KEK). In production: HSM / KMS. Here: base64 env var or a key file
    # created on first start with restrictive permissions.
    MASTER_KEY_B64: str = ""
    MASTER_KEY_FILE: Path = BASE_DIR / "data" / "keys" / "master.key"

    # ---- Sessions / tokens ----------------------------------------------------
    SESSION_TTL_MINUTES: int = 30
    STEPUP_TTL_SECONDS: int = 120
    CHALLENGE_TTL_SECONDS: int = 120
    CLOCK_SKEW_SECONDS: int = 60

    # ---- Account protection ---------------------------------------------------
    MAX_FAILED_ATTEMPTS: int = 5
    LOCKOUT_MINUTES: int = 15
    LOGIN_RATE_PER_MINUTE: int = 20  # per client IP

    # ---- Workstation (device) authenticator -----------------------------------
    REQUIRE_WORKSTATION_SIGNATURE: bool = True

    # ---- Biometric thresholds (cosine similarity) - values from docs/evaluation/RESULTATS.md --
    FACE_THRESHOLD: float = 0.40            # LOW / HIGH  (FAR ~0.04 % on LFW)
    FACE_THRESHOLD_CRITICAL: float = 0.45   # CRITICAL    (FAR ~0.01 % on LFW)
    FACE_DUPLICATE_THRESHOLD: float = 0.55  # 1:N anti-duplicate at enrolment only
    ENROL_CONSISTENCY_FACE: float = 0.45
    MULTI_FRAME_TOP_K: int = 3              # multi-instance fusion: mean of the k best frontal frames

    # ---- Multimodal score fusion (face + fingerprint) - calibrated by scripts/evaluate_fusion.py --
    # Fitted on the calibration fold only (LFW x FVC2002/2004 chimeric subjects, fingers 101-105),
    # measured on the held-out test fold: see docs/evaluation/FUSION_RESULTATS.md.
    # Robust min-max bounds: impostor median -> 0, genuine median -> 1 (clipped).
    FUSION_FACE_LO: float = 0.103
    FUSION_FACE_HI: float = 0.742
    FUSION_FP_LO: float = 2.0
    FUSION_FP_HI: float = 28.5
    FUSION_W_FACE: float = 0.55               # minimises FRR at FAR <= 0.1 % on calibration
    FUSION_THRESHOLD: float = 0.273           # LOW / HIGH: FAR <= 0.1 % on calibration
    FUSION_FACE_FLOOR: float = 0.31           # LOW / HIGH: face must weakly agree (face FAR ~1 %),
                                              # so a fake fingerprint + any face does not pass
    CRITICAL_REQUIRES_FUSION: bool = True     # CRITICAL: face + fingerprint fusion is MANDATORY
                                              # (face alone is refused); False restores face-only
    FUSION_THRESHOLD_CRITICAL: float = 0.56   # CRITICAL: > max(w, 1-w), neither modality alone
                                              # suffices; face must also reach FACE_THRESHOLD

    # ---- Face quality / liveness ----------------------------------------------
    FACE_MIN_SIZE_PX: int = 80
    FACE_MIN_SHARPNESS: float = 25.0
    FACE_DETECT_SCORE: float = 0.80
    LIVENESS_YAW_TURN: float = 0.17    # nose offset / inter-ocular distance
    LIVENESS_YAW_FRONTAL: float = 0.10
    LIVENESS_INVERT_YAW: bool = False  # flip if your capture pipeline mirrors frames
    LIVENESS_MIN_FRAMES: int = 4

    # ---- Limits ---------------------------------------------------------------
    MAX_BODY_BYTES: int = 12 * 1024 * 1024
    MAX_IMAGE_BYTES: int = 1_500_000
    MAX_FRAMES: int = 10

    # ---- Retention policy (days) ----------------------------------------------
    AUDIT_RETENTION_DAYS: int = 365
    CHALLENGE_RETENTION_HOURS: int = 24

    # ---- Bootstrap admin (password printed once if empty) ---------------------
    BOOTSTRAP_ADMIN_USERNAME: str = "secadmin"
    BOOTSTRAP_ADMIN_PASSWORD: str = ""

    PRIVACY_NOTICE_VERSION: str = "2026-12-v2"
    CNDP_AUTHORISATION_REF: str = "A-XXXX/2026 (à obtenir avant déploiement réel)"

    # ------------------------------------------------------------------------
    def db_url(self, name: str) -> str:
        explicit = {"identity": self.IDENTITY_DB_URL, "vault": self.VAULT_DB_URL,
                    "audit": self.AUDIT_DB_URL}[name]
        if explicit:
            return explicit
        self.DATA_DIR.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(self.DATA_DIR / f'{name}.db').as_posix()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
