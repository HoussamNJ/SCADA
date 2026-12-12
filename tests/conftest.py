"""Test configuration: isolated data dir + fixed master key, set BEFORE importing the app."""
import base64
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="bioauth-test-")
os.environ.update({
    "DATA_DIR": _tmp,
    "MASTER_KEY_B64": base64.b64encode(b"\x07" * 32).decode(),
    "BOOTSTRAP_ADMIN_PASSWORD": "Admin-Passw0rd!x",
    "APP_ENV": "test",
    "LOGIN_RATE_PER_MINUTE": "1000",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tests import fakes  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def fake_biometrics(monkeypatch):
    from app.biometrics.face import face_engine
    monkeypatch.setattr(face_engine, "analyse", fakes.fake_face_analyse)
    return fakes
