"""Launcher.

    python run.py                 # http://127.0.0.1:8000  (localhost = secure context for camera/WebCrypto)
    python run.py --https         # https://localhost:8443 with the local PKI (python scripts/gen_pki.py)
"""
import argparse
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--https", action="store_true")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int)
    a = ap.parse_args()
    kw = {}
    if a.https:
        pki = ROOT / "data" / "pki"
        if not (pki / "server.crt").exists():
            sys.exit("Certificat absent : lancez d'abord  python scripts/gen_pki.py")
        kw = {"ssl_certfile": str(pki / "server.crt"), "ssl_keyfile": str(pki / "server.key")}
    port = a.port or (8443 if a.https else 8000)
    print(f"SCADA-BioAuth -> {'https' if a.https else 'http'}://{'localhost' if a.host in ('127.0.0.1', '0.0.0.0') else a.host}:{port}/")
    uvicorn.run("app.main:app", host=a.host, port=port, proxy_headers=False, server_header=False, **kw)
