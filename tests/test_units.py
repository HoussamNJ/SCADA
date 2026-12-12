"""Unit tests: crypto, vault, audit chain, policy, liveness, sample digest."""
import json

import numpy as np
import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import text

from app.biometrics import liveness
from app.biometrics.face import FaceObservation
from app.biometrics.samples import digest_samples
from app.core.errors import AppError
from app.decision import policy
from app.decision.policy import Level
from app.security.crypto import keys
from app.storage import audit
from app.storage.db import dbs


@pytest.fixture(scope="module", autouse=True)
def _tables(client):  # ensures lifespan (create_all) ran
    yield


def test_aead_roundtrip_and_owner_binding():
    s = keys.seal(b"template", b"subject-A|face|v1", "biometric-template")
    assert keys.open(s, b"subject-A|face|v1", "biometric-template") == b"template"
    with pytest.raises(InvalidTag):           # template moved to another identity
        keys.open(s, b"subject-B|face|v1", "biometric-template")
    with pytest.raises(InvalidTag):           # key separation between purposes
        keys.open(s, b"subject-A|face|v1", "totp-secret")


def test_vault_encrypts_and_detects_tampering():
    from app.storage.vault import vault
    v = np.random.default_rng(1).standard_normal(128).astype(np.float32)
    vault.store("subj-unit", "face", "m1", v, 0.9, 3)
    assert np.allclose(vault.load("subj-unit", "face"), v)
    with dbs.vault_engine.begin() as c:
        raw = c.execute(text("SELECT ciphertext FROM templates WHERE subject_id='subj-unit'")).scalar()
        assert v.tobytes() not in raw                       # not stored in clear
        c.execute(text("UPDATE templates SET ciphertext=:c WHERE subject_id='subj-unit'"),
                  {"c": bytes([raw[0] ^ 1]) + raw[1:]})
    with pytest.raises(AppError):
        vault.load("subj-unit", "face")
    assert vault.delete("subj-unit") == 1
    assert vault.load("subj-unit", "face") is None


def test_audit_chain_detects_tampering():
    for i in range(3):
        audit.record("TEST", "EVENT", "info", n=i)
    assert audit.verify()["valid"]
    with dbs.audit_engine.begin() as c:
        seq = c.execute(text("SELECT max(seq) FROM audit_events")).scalar() - 1
        c.execute(text("UPDATE audit_events SET details=:d WHERE seq=:s"),
                  {"d": json.dumps({"n": 999}), "s": seq})
    r = audit.verify()
    assert not r["valid"] and r["broken_at"] == seq
    # restore a consistent chain for the other tests: drop tampered tail
    with dbs.audit_engine.begin() as c:
        c.execute(text("DELETE FROM audit_events WHERE seq >= :s"), {"s": seq})
    assert audit.verify()["valid"]


@pytest.mark.parametrize("level,factors,granted,degraded", [
    (Level.READ, {"pwd"}, True, False),
    (Level.LOW, {"pwd"}, False, False),
    (Level.LOW, {"pwd", "device", "face"}, True, False),
    (Level.LOW, {"pwd", "device", "otp"}, True, False),               # alternative method
    (Level.LOW, {"pwd", "face"}, False, False),                       # no workstation proof
    (Level.HIGH, {"pwd", "device", "face"}, False, False),            # liveness missing
    (Level.HIGH, {"pwd", "device", "face", "face_live"}, True, False),
    (Level.HIGH, {"pwd", "device", "otp"}, True, True),               # degraded mode
    (Level.CRITICAL, {"pwd", "device", "face", "face_live"}, False, False),           # no OTP, not strict
    (Level.CRITICAL, {"pwd", "device", "face", "face_live", "otp"}, False, False),    # below strict threshold
    (Level.CRITICAL, {"pwd", "device", "face", "face_live", "face_strict_live"}, False, False),  # OTP missing
    (Level.CRITICAL, {"pwd", "device", "face", "face_live", "face_strict_live", "otp"}, True, False),
    (Level.CRITICAL, {"pwd", "device", "otp"}, False, False),          # never OTP alone
    (Level.CRITICAL, {"pwd", "face_strict_live", "otp"}, False, False),  # no workstation
])
def test_policy_matrix(level, factors, granted, degraded):
    d = policy.evaluate(level, factors)
    assert (d.granted, d.degraded) == (granted, degraded), d.reason


def test_otp_required_only_for_critical():
    assert [policy.otp_required(lv) for lv in Level] == [False, False, False, True]


def test_samples_digest_binds_order_and_content():
    a, b = "data:image/jpeg;base64,AAA", "data:image/jpeg;base64,BBB"
    assert digest_samples([a, b]) != digest_samples([b, a])
    assert digest_samples([a]) != digest_samples([a, a])
    assert len(digest_samples([])) == 64


def _obs(yaws):
    return [FaceObservation(np.ones(4), y, 0.9) for y in yaws]


def test_liveness():
    assert liveness.evaluate("turn_left", _obs([0, 0, .2, .3, .1, 0]), 6).passed
    assert not liveness.evaluate("turn_right", _obs([0, 0, .2, .3, .1, 0]), 6).passed     # wrong way
    assert not liveness.evaluate("turn_left", _obs([0, 0, 0, 0, 0, 0]), 6).passed         # photo
    assert not liveness.evaluate("turn_left", _obs([0, 0, .2, .3, .1, 0]), 2).passed      # duplicates
    # shuffled photo set: right poses present but no frontal -> turn -> back trajectory
    assert not liveness.evaluate("turn_left", _obs([.3, .25, 0, .05, .2, .28]), 6).passed  # never comes back
    assert not liveness.evaluate("turn_left", _obs([.3, 0, .05, .02, 0, .1]), 6).passed    # turned before frontal
    assert not liveness.evaluate("turn_left", _obs([0, .25, -.2, 0, .3, 0]), 6).passed     # both directions
    assert not liveness.evaluate("turn_left", _obs([0, .3, 0, .25, .02, 0]), 6).passed     # two excursions
    assert not liveness.evaluate("turn_left", _obs([0, .05, .3, .05, 0, 0]), 6).passed     # single-frame flick
    # real capture (off-centre webcam, resting yaw ~ +0.07, late turn to the right) must pass
    real = [.06, .08, .09, .08, -.07, -.32, .02, .11]
    assert liveness.evaluate("turn_right", _obs(real), 8).passed
    assert not liveness.evaluate("turn_left", _obs(real), 8).passed
