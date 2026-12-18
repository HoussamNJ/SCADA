"""End-to-end security chain through the REST API (fake biometric engines, real crypto)."""
import base64
import time

import cv2
import numpy as np
import pyotp
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from app.biometrics.samples import digest_samples
from app.security import workstation as wscrypto
from tests import fakes

PWD = "Str0ng-Passw0rd!"
S = {}


def login(client, username, password=PWD, otp=None):
    r = client.post("/api/auth/login", json={"username": username, "password": password, "otp": otp})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["user"]


def sign(priv, msg: bytes) -> str:
    der = priv.sign(msg, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return base64.b64encode(r.to_bytes(32, "big") + s.to_bytes(32, "big")).decode()   # WebCrypto format


def clear_password_flag():
    from app.storage.db import dbs
    from app.storage.models import User
    with dbs.Identity() as db:
        for u in db.query(User).all():
            u.must_change_password = False
        db.commit()


def test_initial_password_must_be_changed(client):
    admin, user = login(client, "secadmin", "Admin-Passw0rd!x")
    assert user["must_change_password"]
    r = client.get("/api/admin/users", headers=admin)
    assert r.status_code == 403 and r.json()["error"] == "password_change_required"
    assert client.get("/api/auth/me", headers=admin).status_code == 200      # profile still reachable


def enable_totp(client, h, username):
    r = client.post("/api/auth/totp/enrol", headers=h).json()
    totp = pyotp.TOTP(r["secret"])
    assert client.post("/api/auth/totp/confirm", headers=h, json={"code": totp.now()}).status_code == 200
    S.setdefault("totp", {})[username] = totp
    return totp


def fresh_otp(username):
    """Current TOTP code, after clearing the anti-reuse marker (tests run faster than 30 s steps)."""
    from app.storage.db import dbs
    from app.storage.models import User
    with dbs.Identity() as db:
        u = db.query(User).filter_by(username=username).one()
        u.totp_last_step = None
        db.commit()
    return S["totp"][username].now()


@pytest.fixture(scope="module")
def setup(client):
    clear_password_flag()
    admin, _ = login(client, "secadmin", "Admin-Passw0rd!x")
    S["admin"] = admin
    ids = {}
    for username, role, person in [("cq.youssef", "shift_supervisor", 1), ("op.amina", "operator", 2),
                                   ("op.karim", "operator", 4), ("audit.salma", "auditor", None)]:
        r = client.post("/api/admin/users", headers=admin, json={
            "username": username, "display_name": username, "role": role, "initial_password": PWD})
        assert r.status_code == 201, r.text
        ids[username] = (r.json()["id"], person)
    S["ids"] = ids
    clear_password_flag()   # simulate first-login password change (tested separately)
    priv = ec.generate_private_key(ec.SECP256R1())
    spki = base64.b64encode(priv.public_key().public_bytes(serialization.Encoding.DER,
                            serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    r = client.post("/api/admin/workstations", headers=admin, json={"name": "HMI-01", "public_key_spki": spki})
    assert r.status_code == 201
    S["ws"] = (r.json()["id"], priv)
    return S


def test_enrolment_requires_notice_then_activates(client, setup, fake_biometrics):
    a = S["admin"]
    uid, person = S["ids"]["cq.youssef"]
    r = client.post(f"/api/admin/users/{uid}/enrol/face", headers=a, json={"frames": [fakes.frame(person, 0, i) for i in range(4)]})
    assert r.json()["error"] == "notice_required"
    for name in ("cq.youssef", "op.amina", "op.karim"):
        uid, person = S["ids"][name]
        assert client.post(f"/api/admin/users/{uid}/notice", headers=a).status_code == 200
        r = client.post(f"/api/admin/users/{uid}/enrol/face", headers=a,
                        json={"frames": [fakes.frame(person, 0, i) for i in range(4)]})
        assert r.status_code == 200 and r.json()["status"] == "active", r.text
    # templates are exposed as metadata only
    u = client.get(f"/api/admin/users/{uid}", headers=a).json()
    assert {t["modality"] for t in u["templates"]} == {"face"}
    assert all("ciphertext" not in t and "vector" not in t for t in u["templates"])


def test_duplicate_identity_rejected(client, setup, fake_biometrics):
    a = S["admin"]
    r = client.post("/api/admin/users", headers=a, json={"username": "op.clone", "display_name": "Clone",
                                                         "role": "operator", "initial_password": PWD})
    uid = r.json()["id"]
    client.post(f"/api/admin/users/{uid}/notice", headers=a)
    r = client.post(f"/api/admin/users/{uid}/enrol/face", headers=a, json={"frames": [fakes.frame(1, 0, i) for i in range(4)]})
    assert r.status_code == 409 and r.json()["error"] == "duplicate_identity"


def stepup(client, h, user_id, action, params, person_face, sign_it=True, otp=None, face=True, frames=None,
           fingerprint=None, signed_fingerprint=None, signed_samples=None):
    ch = client.post("/api/stepup/challenge", headers=h, json={"action": action, "params": params})
    assert ch.status_code == 200, ch.text
    ch = ch.json()
    if frames is None:
        frames = fakes.liveness_burst(person_face, ch["liveness"]["action"]) if face else []
    ts = int(time.time())
    body = {"challenge_id": ch["challenge_id"], "nonce": ch["nonce"], "ts": ts, "frames": frames, "otp": otp}
    if fingerprint is not None:
        body["fingerprint"] = fingerprint
    if sign_it:
        ws_id, priv = S["ws"]
        samples = list(frames) + ([f"fingerprint:{signed_fingerprint or fingerprint}"] if fingerprint is not None else [])
        if signed_samples is not None:
            samples = signed_samples
        msg = wscrypto.canonical_message(challenge_id=ch["challenge_id"], nonce=ch["nonce"], action=action,
                                         params_hash=ch["params_hash"], user_id=user_id, ts=ts,
                                         samples_digest=digest_samples(samples))
        body.update(workstation_id=ws_id, signature=sign(priv, msg))
    return ch, body, client.post("/api/stepup/verify", headers=h, json=body)


def fingerprint_scan(person: int, angle: int) -> str:
    rng = np.random.default_rng(person)
    y, x = np.mgrid[:320, :320].astype(float)
    ridges = np.sin(0.61 * x + 1.8 * np.cos(y / 16) + np.sin((x + y) / 29))
    image = (127 + 95 * ridges).astype(np.uint8)
    for px, py in rng.integers(7, 313, size=(160, 2)):
        cv2.circle(image, (int(px), int(py)), 3, 245, -1)
    matrix = cv2.getRotationMatrix2D((160, 160), angle, 1)
    rotated = cv2.warpAffine(image, matrix, (320, 320), borderValue=128)
    return base64.b64encode(cv2.imencode(".png", rotated)[1].tobytes()).decode()


def test_fingerprint_alternative_replay_and_risk_policy(client, setup):
    admin = S["admin"]
    username = "cq.empreinte"
    created = client.post("/api/admin/users", headers=admin, json={
        "username": username, "display_name": "Test empreinte", "role": "shift_supervisor",
        "initial_password": PWD})
    assert created.status_code == 201, created.text
    uid = created.json()["id"]
    root = f"/api/admin/users/{uid}"
    initial = {"fingerprint": fingerprint_scan(8, 0)}
    assert client.post(f"{root}/enrol/fingerprint", headers=admin, json=initial).json()["error"] == "notice_required"
    assert client.post(f"{root}/notice", headers=admin).status_code == 200
    enrolled = client.post(f"{root}/enrol/fingerprint", headers=admin, json=initial)
    assert enrolled.status_code == 200 and enrolled.json()["status"] == "active", enrolled.text
    clear_password_flag()
    h, _ = login(client, username)
    low = ("pump.set_speed", {"pump_id": "P1", "speed": 60})
    high = ("alarm.set_threshold", {"name": "ph_min", "value": 6.5})

    def verify_sample(command, sample, **kwargs):
        return stepup(client, h, uid, *command, None, face=False, fingerprint=sample, **kwargs)

    fresh = fingerprint_scan(8, 4)
    ch, _, r = verify_sample(low, fresh, signed_fingerprint=fingerprint_scan(8, 3))
    assert ch["fingerprint_available"] and not ch["face_available"]
    assert r.status_code == 401, r.text
    _, _, r = verify_sample(low, initial["fingerprint"])
    assert r.status_code == 409 and r.json()["error"] == "fingerprint_replayed", r.text
    _, _, r = verify_sample(low, fresh)
    result = r.json()
    assert r.status_code == 200 and result["granted"] and {"device", "fingerprint"} <= set(result["factors"]), r.text
    executed = client.post("/api/scada/commands", headers={**h, "X-StepUp-Token": result["step_up_token"]},
                           json={"action": low[0], "params": low[1]})
    assert executed.status_code == 200 and executed.json()["executed"], executed.text
    _, _, r = verify_sample(low, fresh)
    assert r.status_code == 409 and r.json()["error"] == "fingerprint_replayed", r.text

    _, _, r = verify_sample(high, fingerprint_scan(8, -4))
    assert r.status_code == 200 and not r.json()["granted"] and "TOTP" in r.json()["reason"], r.text
    enable_totp(client, h, username)
    _, _, r = verify_sample(high, fingerprint_scan(9, 2), otp=fresh_otp(username))
    assert r.status_code == 200 and not r.json()["granted"], r.text
    _, _, r = verify_sample(high, fingerprint_scan(8, 6), otp=fresh_otp(username))
    assert r.status_code == 200 and r.json()["granted"] and r.json()["degraded"], r.text
    # CRITICAL needs the face + fingerprint fusion: a fingerprint-only account cannot even start it
    r = client.post("/api/stepup/challenge", headers=h,
                    json={"action": "dosing.set_setpoint", "params": {"reagent": "chlore", "value": 1}})
    assert r.status_code == 403 and r.json()["error"] == "fusion_enrolment_required", r.text

    deleted = client.delete(f"{root}/templates/fingerprint", headers=admin)
    assert deleted.status_code == 200 and deleted.json()["status"] == "pending_enrolment", deleted.text


def test_multimodal_fusion_face_and_fingerprint(client, setup, fake_biometrics):
    """Face burst + fingerprint scan in one request: the decision rests on the fused score."""
    admin = S["admin"]
    username, person = "cq.fusion", 5
    created = client.post("/api/admin/users", headers=admin, json={
        "username": username, "display_name": "Test fusion", "role": "shift_supervisor", "initial_password": PWD})
    assert created.status_code == 201, created.text
    uid = created.json()["id"]
    root = f"/api/admin/users/{uid}"
    assert client.post(f"{root}/notice", headers=admin).status_code == 200
    r = client.post(f"{root}/enrol/face", headers=admin, json={"frames": [fakes.frame(person, 0, i) for i in range(4)]})
    assert r.status_code == 200, r.text
    r = client.post(f"{root}/enrol/fingerprint", headers=admin, json={"fingerprint": fingerprint_scan(12, 0)})
    assert r.status_code == 200, r.text
    clear_password_flag()
    h, _ = login(client, username)
    low = ("pump.set_speed", {"pump_id": "P2", "speed": 50})
    high = ("alarm.set_threshold", {"name": "ph_max", "value": 8.5})
    critical = ("dosing.set_setpoint", {"reagent": "chlore", "value": 1.2})

    # nominal LOW: fused decision, single-modality factors are not granted on their own
    ch, _, r = stepup(client, h, uid, *low, person, fingerprint=fingerprint_scan(12, 3))
    assert ch["fusion_available"]
    res = r.json()
    assert r.status_code == 200 and res["granted"], r.text
    assert "multimodal" in res["factors"] and "face" not in res["factors"] and "fingerprint" not in res["factors"]
    assert 0 <= res["fusion"]["score"] <= 1 and res["fusion"]["match"]

    # the workstation signature must cover BOTH sample types (fingerprint left out -> rejected)
    def frames_only(ch_action):
        return fakes.liveness_burst(person, ch_action)
    ch = client.post("/api/stepup/challenge", headers=h, json={"action": low[0], "params": low[1]}).json()
    frames = frames_only(ch["liveness"]["action"])
    scan = fingerprint_scan(12, 5)
    ts = int(time.time())
    ws_id, priv = S["ws"]
    msg = wscrypto.canonical_message(challenge_id=ch["challenge_id"], nonce=ch["nonce"], action=low[0],
                                     params_hash=ch["params_hash"], user_id=uid, ts=ts,
                                     samples_digest=digest_samples(frames))
    r = client.post("/api/stepup/verify", headers=h, json={
        "challenge_id": ch["challenge_id"], "nonce": ch["nonce"], "ts": ts, "frames": frames,
        "fingerprint": scan, "workstation_id": ws_id, "signature": sign(priv, msg)})
    assert r.status_code == 401 and r.json()["error"] == "bad_signature", r.text

    # HIGH: fused score + face liveness -> full (non-degraded) HIGH
    _, _, r = stepup(client, h, uid, *high, person, fingerprint=fingerprint_scan(12, -3))
    res = r.json()
    assert res["granted"] and not res["degraded"] and "multimodal_live" in res["factors"], r.text

    # impostor face + the victim's genuine fingerprint: liveness identity check fails -> HIGH refused
    _, _, r = stepup(client, h, uid, *high, 4, fingerprint=fingerprint_scan(12, 6))
    res = r.json()
    assert not res["granted"] and "multimodal_live" not in res["factors"], r.text

    # CRITICAL: fusion accepted only with face liveness, face >= FACE_THRESHOLD and TOTP
    enable_totp(client, h, username)
    _, _, r = stepup(client, h, uid, *critical, person, fingerprint=fingerprint_scan(12, -6))
    assert not r.json()["granted"] and "TOTP" in r.json()["reason"], r.text
    ch, _, r = stepup(client, h, uid, *critical, person, fingerprint=fingerprint_scan(12, 2),
                      otp=fresh_otp(username))
    res = r.json()
    assert ch["fusion_required"] and res["granted"], r.text
    assert {"multimodal_strict_live", "otp", "device"} <= set(res["factors"]), r.text
    # face alone (live, strict threshold, valid TOTP) is no longer enough for CRITICAL
    _, _, r = stepup(client, h, uid, *critical, person, otp=fresh_otp(username))
    res = r.json()
    assert not res["granted"] and "face_strict_live" in res["factors"] and "fusion" in res["reason"], r.text
    # fingerprint alone (no face) at CRITICAL is rejected before any scoring
    _, _, r = stepup(client, h, uid, *critical, person, face=False, fingerprint=fingerprint_scan(12, 7),
                     otp=fresh_otp(username))
    assert r.status_code == 403 and r.json()["error"] == "fingerprint_not_allowed", r.text


def test_critical_command_full_chain_and_replays(client, setup, fake_biometrics):
    h, me = login(client, "cq.youssef")
    params = {"reagent": "chlore", "value": 1.5}
    # CRITICAL requires the face + fingerprint fusion: no fingerprint enrolled -> no challenge
    r = client.post("/api/stepup/challenge", headers=h, json={"action": "dosing.set_setpoint", "params": params})
    assert r.status_code == 403 and r.json()["error"] == "fusion_enrolment_required", r.text
    r = client.post(f"/api/admin/users/{me['id']}/enrol/fingerprint", headers=S["admin"],
                    json={"fingerprint": fingerprint_scan(21, 0)})
    assert r.status_code == 200, r.text
    # CRITICAL without TOTP: live genuine face + fingerprint fusion is not enough
    ch, body, r = stepup(client, h, me["id"], "dosing.set_setpoint", params, 1, fingerprint=fingerprint_scan(21, 3))
    assert r.status_code == 200 and not r.json()["granted"] and "TOTP" in r.json()["reason"], r.text
    enable_totp(client, h, "cq.youssef")
    ch, body, r = stepup(client, h, me["id"], "dosing.set_setpoint", params, 1, fingerprint=fingerprint_scan(21, -3),
                         otp=fresh_otp("cq.youssef"))
    res = r.json()
    assert r.status_code == 200 and res["granted"] and not res["degraded"], res
    assert {"multimodal", "multimodal_live", "multimodal_strict_live", "otp", "device"} <= set(res["factors"])
    assert res["fusion"]["threshold_critical"] == 0.56 and ch["otp_required"] and ch["fusion_required"]
    # replaying the verify request (same challenge) is blocked
    assert client.post("/api/stepup/verify", headers=h, json=body).json()["error"] == "replay_detected"
    tok = {"X-StepUp-Token": res["step_up_token"], **h}
    # token cannot be used for other parameters (what you approve is what is executed)
    bad = client.post("/api/scada/commands", headers=tok, json={"action": "dosing.set_setpoint",
                                                                "params": {"reagent": "chlore", "value": 2.9}})
    assert bad.status_code == 403 and bad.json()["error"] == "stepup_mismatch"
    ok = client.post("/api/scada/commands", headers=tok, json={"action": "dosing.set_setpoint", "params": params})
    assert ok.status_code == 200 and ok.json()["executed"]
    assert client.get("/api/scada/state", headers=h).json()["state"]["dosing"]["chlore"] == 1.5
    # replaying the step-up token is blocked
    again = client.post("/api/scada/commands", headers=tok, json={"action": "dosing.set_setpoint", "params": params})
    assert again.status_code == 409 and again.json()["error"] == "replay_detected"
    # no token at all
    assert client.post("/api/scada/commands", headers=h, json={"action": "dosing.set_setpoint",
                                                               "params": params}).status_code == 401


def test_impostor_and_spoof_rejected(client, setup, fake_biometrics):
    h, me = login(client, "cq.youssef")
    # impostor face (person 3 is not the supervisor), even with a valid stolen TOTP
    _, _, r = stepup(client, h, me["id"], "disinfection.set", {"enabled": False}, 3, otp=fresh_otp("cq.youssef"))
    assert not r.json()["granted"] and "face" not in r.json()["factors"]
    # TOTP alone never satisfies CRITICAL (no degraded mode: imputability needs the face)
    _, _, r = stepup(client, h, me["id"], "disinfection.set", {"enabled": False}, 1, face=False,
                     otp=fresh_otp("cq.youssef"))
    assert not r.json()["granted"]
    # presentation attack: static photo of the genuine user (no head turn) -> liveness fails
    _, _, r = stepup(client, h, me["id"], "disinfection.set", {"enabled": False}, 1,
                     frames=[fakes.frame(1, 0, i) for i in range(8)], otp=fresh_otp("cq.youssef"))
    res = r.json()
    assert not res["granted"] and res["face"]["match"] and not res["face"]["liveness"]
    # HIGH command, photo replay: face matches but no liveness -> refused
    _, _, r = stepup(client, h, me["id"], "alarm.set_threshold", {"name": "ph_max", "value": 8.7}, 1,
                     frames=[fakes.frame(1, 0, i) for i in range(8)])
    assert not r.json()["granted"] and "face_live" not in r.json()["factors"]
    # missing workstation proof (remote attacker with stolen password)
    _, _, r = stepup(client, h, me["id"], "disinfection.set", {"enabled": False}, 1, sign_it=False)
    assert r.status_code == 401 and r.json()["error"] == "workstation_required"
    login(client, "cq.youssef")  # successful login resets the failure counter


def test_cut_off_face_cannot_match(client, setup, fake_biometrics):
    """Genuine user but face partly outside the image on every frontal frame -> not scored."""
    h, me = login(client, "op.amina")
    frames = [fakes.frame(2, 0, i, cropped=True) for i in range(8)]
    _, _, r = stepup(client, h, me["id"], "pump.set_speed", {"pump_id": "P1", "speed": 55}, 2, frames=frames)
    assert r.status_code == 422 and r.json()["error"] == "acquisition_failed"
    assert "hors champ" in r.json()["message"]
    # a single good frontal frame is not enough either (minimum 2 scored frames)
    frames = [fakes.frame(2, 0, 0)] + [fakes.frame(2, 0, i, cropped=True) for i in range(1, 8)]
    _, _, r = stepup(client, h, me["id"], "pump.set_speed", {"pump_id": "P1", "speed": 55}, 2, frames=frames)
    assert r.status_code == 422


def test_tampered_samples_break_signature(client, setup, fake_biometrics):
    h, me = login(client, "cq.youssef")
    chal = client.post("/api/stepup/challenge", headers=h, json={"action": "pump.set_speed",
                                                                 "params": {"pump_id": "P1", "speed": 70}}).json()
    frames = fakes.liveness_burst(1, chal["liveness"]["action"])
    ts = int(time.time())
    ws_id, priv = S["ws"]
    msg = wscrypto.canonical_message(challenge_id=chal["challenge_id"], nonce=chal["nonce"], action="pump.set_speed",
                                     params_hash=chal["params_hash"], user_id=me["id"], ts=ts,
                                     samples_digest=digest_samples(frames))
    frames[0] = fakes.frame(3)      # injected after signing (man-in-the-middle)
    r = client.post("/api/stepup/verify", headers=h, json={
        "challenge_id": chal["challenge_id"], "nonce": chal["nonce"], "ts": ts, "frames": frames,
        "workstation_id": ws_id, "signature": sign(priv, msg)})
    assert r.status_code == 401 and r.json()["error"] == "bad_signature"


def test_low_and_degraded_modes(client, setup, fake_biometrics):
    h, me = login(client, "op.amina")
    _, _, r = stepup(client, h, me["id"], "pump.set_speed", {"pump_id": "P2", "speed": 65}, 2)
    assert r.json()["granted"] and not r.json()["degraded"]
    # HIGH, nominal: live face
    _, _, r = stepup(client, h, me["id"], "alarm.set_threshold", {"name": "ph_max", "value": 8.6}, 2)
    assert r.json()["granted"] and not r.json()["degraded"] and "face_live" in r.json()["factors"]
    # degraded HIGH: face impossible, TOTP only -> granted but flagged degraded
    enable_totp(client, h, "op.amina")
    _, _, r = stepup(client, h, me["id"], "alarm.set_threshold", {"name": "ph_max", "value": 8.6}, 2,
                     face=False, otp=fresh_otp("op.amina"))
    assert r.json()["granted"] and r.json()["degraded"], r.json()
    # a reused TOTP code is rejected
    code = fresh_otp("op.amina")
    _, _, r = stepup(client, h, me["id"], "pump.set_speed", {"pump_id": "P2", "speed": 60}, 2, face=False, otp=code)
    assert r.json()["granted"]
    _, _, r = stepup(client, h, me["id"], "pump.set_speed", {"pump_id": "P2", "speed": 61}, 2, face=False, otp=code)
    assert r.status_code == 200 and not r.json()["granted"] and "Code TOTP invalide." in r.json()["warnings"]
    login(client, "op.amina")  # reset failure counter


def test_rbac(client, setup):
    h, _ = login(client, "op.amina")
    r = client.post("/api/stepup/challenge", headers=h, json={"action": "dosing.set_setpoint",
                                                              "params": {"reagent": "chlore", "value": 1.2}})
    assert r.status_code == 403                                  # operator: no CRITICAL clearance
    assert client.get("/api/admin/users", headers=h).status_code == 403
    assert client.get("/api/audit/events", headers=h).status_code == 403
    assert client.get("/api/scada/state", headers=S["admin"]).status_code == 403   # SoD: admin can't operate
    assert client.get("/api/audit/verify", headers=S["admin"]).status_code == 403  # nor read audit
    ha, _ = login(client, "audit.salma")
    assert client.get("/api/audit/verify", headers=ha).json()["valid"]
    assert client.post("/api/admin/users", headers=ha, json={}).status_code in (403, 422)


def test_lockout_after_failures(client, setup, fake_biometrics):
    h, me = login(client, "op.karim")
    for _ in range(5):
        _, _, r = stepup(client, h, me["id"], "pump.set_speed", {"pump_id": "P1", "speed": 50}, 3)
        assert not r.json()["granted"]
    r = client.post("/api/stepup/challenge", headers=h, json={"action": "pump.set_speed",
                                                              "params": {"pump_id": "P1", "speed": 50}})
    assert r.status_code == 423
    assert client.post(f"/api/admin/users/{me['id']}/unlock", headers=S["admin"]).status_code == 200


def test_revocation_destroys_templates(client, setup, fake_biometrics):
    a = S["admin"]
    uid, _ = S["ids"]["op.karim"]
    r = client.post(f"/api/admin/users/{uid}/revoke", headers=a, json={"reason": "fin d'habilitation"})
    assert r.json()["templates_deleted"] == 1
    assert client.post("/api/auth/login", json={"username": "op.karim", "password": PWD}).status_code == 401
    assert client.get(f"/api/admin/users/{uid}", headers=a).json()["templates"] == []
    # admin cannot revoke themselves (separation of duties)
    me = client.get("/api/auth/me", headers=a).json()
    assert client.post(f"/api/admin/users/{me['id']}/revoke", headers=a, json={}).status_code == 403


def test_audit_trail_complete_and_intact(client, setup):
    ha, _ = login(client, "audit.salma")
    events = client.get("/api/audit/events?limit=1000", headers=ha).json()
    kinds = {e["event"] for e in events}
    assert {"ENROL_FACE", "STEPUP", "COMMAND_EXECUTED", "REPLAY_ATTEMPT", "USER_REVOKED",
            "ACCOUNT_LOCKED", "ENROL_DUPLICATE", "LOGIN"} <= kinds
    assert client.get("/api/audit/verify", headers=ha).json()["valid"]


def test_security_headers(client):
    r = client.get("/ui/index.html")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
