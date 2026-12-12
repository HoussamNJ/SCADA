"""Download the pretrained models and verify their SHA-256 (supply-chain integrity).

    python scripts/download_models.py

  yunet.onnx               OpenCV Zoo - YuNet face detector (MIT)
  sface.onnx               OpenCV Zoo - SFace face recognition (Apache-2.0)
"""
import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

MODELS = Path(__file__).resolve().parent.parent / "models"
FILES = {
    "yunet.onnx": ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
                   "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "sface.onnx": ("https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
                   "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url: str, dest: Path) -> None:
    print(f"  -> {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url) as r, tmp.open("wb") as f:
        shutil.copyfileobj(r, f)
    tmp.replace(dest)


def main() -> int:
    MODELS.mkdir(exist_ok=True)
    ok = True
    for name, (url, digest) in FILES.items():
        dest = MODELS / name
        if not dest.exists() or sha256(dest) != digest:
            print(f"[download] {name}")
            fetch(url, dest)
        actual = sha256(dest)
        if actual != digest:
            print(f"[ERREUR] empreinte SHA-256 inattendue pour {name} : {actual}")
            dest.unlink()
            ok = False
        else:
            print(f"[ok] {name}  sha256={digest[:16]}…")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
