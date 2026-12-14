from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LoginIn(BaseModel):
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=1, max_length=128)
    otp: str | None = Field(default=None, max_length=8)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    display_name: str
    role: str
    status: str
    must_change_password: bool
    created_at: datetime | None = None
    clearance_expires_at: datetime | None = None
    notice_version: str | None = None


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class OtpIn(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class ChallengeIn(BaseModel):
    action: str = Field(max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)


class VerifyIn(BaseModel):
    challenge_id: str = Field(max_length=64)
    nonce: str = Field(max_length=64)
    ts: int
    frames: list[str] = Field(default_factory=list, max_length=10)
    fingerprint: str | None = Field(default=None, min_length=1)
    otp: str | None = Field(default=None, max_length=8)
    workstation_id: str | None = Field(default=None, max_length=36)
    signature: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def one_biometric_sample_type(self):
        if self.frames and self.fingerprint is not None:
            raise ValueError("Choisissez le visage ou l'empreinte digitale.")
        return self


class CommandIn(BaseModel):
    action: str = Field(max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)


class UserCreateIn(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9._-]{3,40}$")
    display_name: str = Field(min_length=2, max_length=80)
    role: str
    initial_password: str = Field(max_length=128)
    clearance_days: int | None = Field(default=365, ge=1, le=1825)


class ReasonIn(BaseModel):
    reason: str = Field(default="", max_length=200)


class EnrolFaceIn(BaseModel):
    frames: list[str] = Field(min_length=3, max_length=10)


class EnrolFingerprintIn(BaseModel):
    fingerprint: str = Field(min_length=1)


class WorkstationIn(BaseModel):
    name: str = Field(min_length=2, max_length=64)
    location: str = Field(default="Salle de contrôle", max_length=64)
    public_key_spki: str = Field(max_length=400)
