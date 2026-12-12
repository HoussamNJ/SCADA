"""Password hashing (bcrypt, cost 12) and a minimal password policy."""
import bcrypt

from app.core.errors import AppError

MIN_LENGTH = 12


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        # constant-ish time: still burn a hash computation for unknown users
        bcrypt.checkpw(b"dummy-password", _DUMMY)
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode())
    except ValueError:
        return False


def check_policy(password: str) -> None:
    classes = sum([any(c.islower() for c in password), any(c.isupper() for c in password),
                   any(c.isdigit() for c in password), any(not c.isalnum() for c in password)])
    if len(password) < MIN_LENGTH or classes < 3:
        raise AppError(f"Mot de passe trop faible : {MIN_LENGTH} caractères minimum et au moins "
                       "3 classes (minuscule, majuscule, chiffre, symbole).", code="weak_password")
    if len(password.encode()) > 72:
        raise AppError("Mot de passe trop long (72 octets max).", code="weak_password")


_DUMMY = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt(rounds=12))
