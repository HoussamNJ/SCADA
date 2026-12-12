"""Build the deliverable archive  projet_final_Groupe<NUM>_v1.0.0.zip

    python scripts/package.py --group 3

Excludes secrets and runtime data (data/: master key, databases, PKI private keys),
downloaded models, virtualenv and caches - the archive is safe to hand in.
"""
import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCLUDE_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "models", "data", ".idea", ".vscode"}
EXCLUDE_FILES = {".env", "scores.npz"}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", required=True, help="numéro du groupe")
    ap.add_argument("--version", default="1.0.0")
    a = ap.parse_args()
    out = ROOT.parent / f"projet_final_Groupe{a.group}_v{a.version}.zip"
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(ROOT.rglob("*")):
            rel = p.relative_to(ROOT)
            if p.is_dir() or any(part in EXCLUDE_DIRS for part in rel.parts) or p.name in EXCLUDE_FILES:
                continue
            z.write(p, Path(out.stem) / rel)
            n += 1
        z.writestr(f"{out.stem}/data/.gitkeep", "")
    print(f"{out}  ({n} fichiers, {out.stat().st_size // 1024} Ko)")
