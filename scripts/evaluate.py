"""Face biometric evaluation: FAR / FRR / EER, threshold analysis, multi-instance fusion,
robustness and per-subject dispersion.

Uses the SAME engine as the production code (app.biometrics.face) and the same template policy
(mean of N enrolment samples, L2-normalised, cosine similarity).

    python scripts/evaluate.py --lfw ../eval-data/lfw

Dataset (public, research use): LFW - Labeled Faces in the Wild  http://vis-www.cs.umass.edu/lfw/

Fusion. The system is single-modality (face). The fusion evaluated here is *multi-instance
score-level fusion*: several probe images of the same face are compared to the template and
their scores combined (mean, mean of the top-k, max). Production uses "mean of the 3 best
frontal frames" of the liveness burst. LFW probes are distinct photos, which is a more
independent (thus optimistic) setting than consecutive video frames: see RESULTATS.md.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.biometrics.face import face_engine, l2n  # noqa: E402
from app.config import settings  # noqa: E402
from app.core.errors import AcquisitionError  # noqa: E402

RNG = np.random.default_rng(42)
T_STD, T_CRIT = settings.FACE_THRESHOLD, settings.FACE_THRESHOLD_CRITICAL


# --------------------------------------------------------------------------- metrics
def rates(gen: np.ndarray, imp: np.ndarray, thr: float) -> tuple[float, float]:
    return float(np.mean(imp >= thr)), float(np.mean(gen < thr))


def roc(gen, imp, n=2001):
    lo, hi = min(gen.min(), imp.min()), max(gen.max(), imp.max())
    ts = np.linspace(lo, hi, n)
    far = np.array([np.mean(imp >= t) for t in ts])
    frr = np.array([np.mean(gen < t) for t in ts])
    return ts, far, frr


def eer(gen, imp):
    ts, far, frr = roc(gen, imp)
    i = int(np.argmin(np.abs(far - frr)))
    return float((far[i] + frr[i]) / 2), float(ts[i])


def thr_at_far(gen, imp, target):
    ts, far, frr = roc(gen, imp, 4001)
    ok = np.where(far <= target)[0]
    i = ok[0] if len(ok) else len(ts) - 1
    return float(ts[i]), float(frr[i]), float(far[i])


def summary(name, gen, imp) -> dict:
    e, t_eer = eer(gen, imp)
    d = {"name": name, "genuine": int(len(gen)), "impostor": int(len(imp)), "eer": round(e, 4),
         "thr_eer": round(t_eer, 4),
         "dprime": round(float(abs(gen.mean() - imp.mean()) / np.sqrt((gen.var() + imp.var()) / 2)), 2),
         "max_impostor": round(float(imp.max()), 4), "min_genuine": round(float(gen.min()), 4)}
    for target in (0.001, 0.0001):
        t, frr, far = thr_at_far(gen, imp, target)
        d[f"thr_far{target}"] = round(t, 4)
        d[f"frr_at_far{target}"] = round(frr, 4)
    for label, thr in (("std", T_STD), ("critical", T_CRIT)):
        far, frr = rates(gen, imp, thr)
        d[f"{label}_thr"] = thr
        d[f"{label}_far"] = round(far, 6)
        d[f"{label}_frr"] = round(frr, 4)
        d[f"{label}_false_accepts"] = int(np.sum(imp >= thr))
    return d


# --------------------------------------------------------------------------- data
DEGRADE_FACE = {
    "flou (gaussien σ=2.5)": lambda im: cv2.GaussianBlur(im, (0, 0), 2.5),
    "sous-exposition (γ=2.2)": lambda im: (255 * (im / 255.0) ** 2.2).astype(np.uint8),
    "JPEG q=10": lambda im: cv2.imdecode(cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 10])[1], 1),
    "occultation bas du visage (masque)": lambda im: _mask(im),
}


def _mask(im):
    out = im.copy()
    h = im.shape[0]
    out[int(h * 0.58):int(h * 0.80), int(im.shape[1] * 0.3):int(im.shape[1] * 0.7)] = (200, 200, 200)
    return out


def face_embed(img):
    try:
        return face_engine.analyse(img, strict=False, pick_central=True).embedding
    except AcquisitionError:
        return None


def load_face(lfw: Path, n_subjects: int, n_enrol: int, n_probe: int):
    people = sorted([p for p in lfw.iterdir() if p.is_dir() and len(list(p.glob("*.jpg"))) >= n_enrol + 2],
                    key=lambda p: p.name)[:n_subjects]
    subjects, fta, total = [], 0, 0
    for p in people:
        files = sorted(p.glob("*.jpg"))[: n_enrol + n_probe]
        imgs = [cv2.imread(str(f)) for f in files]
        embs = []
        for im in imgs:
            total += 1
            e = face_embed(im)
            if e is None:
                fta += 1
            embs.append(e)
        enrol = [e for e in embs[:n_enrol] if e is not None]
        if len(enrol) < 2:
            continue
        subjects.append({"name": p.name, "template": l2n(np.mean(enrol, 0)),
                         "probes": [e for e in embs[n_enrol:] if e is not None],
                         "probe_imgs": [im for im, e in zip(imgs[n_enrol:], embs[n_enrol:]) if e is not None]})
    return subjects, fta / max(total, 1)


# --------------------------------------------------------------------------- scores
def score_sets(subjects, probes_key="probes"):
    T = np.stack([s["template"] for s in subjects])
    gen, imp = [], []
    for i, s in enumerate(subjects):
        for p in s[probes_key]:
            sims = T @ p
            gen.append(sims[i])
            imp.extend(np.delete(sims, i))
    return np.array(gen), np.array(imp)


def fused_sets(subjects, k: int, rule: str, n_window: int | None = None, max_groups: int = 20):
    """Multi-instance score fusion. For every subject, groups of probes are drawn and compared to
    every template; the group score is combined with `rule`:
        mean   : mean of the k scores of a group of k probes
        topk   : mean of the k best scores out of a window of n_window probes (production rule)
        max    : best score out of a window of n_window probes
    """
    T = np.stack([s["template"] for s in subjects])
    gen, imp = [], []
    size = k if rule == "mean" else n_window
    for i, s in enumerate(subjects):
        P = np.stack(s["probes"]) if s["probes"] else None
        if P is None or len(P) < size:
            continue
        S = P @ T.T                       # probes x templates
        groups = list(combinations(range(len(P)), size))
        if len(groups) > max_groups:
            groups = [groups[g] for g in RNG.choice(len(groups), max_groups, replace=False)]
        for g in groups:
            block = np.sort(S[list(g)], axis=0)[::-1]    # sorted desc per template
            if rule == "mean":
                sc = block.mean(0)
            elif rule == "topk":
                sc = block[:k].mean(0)
            else:
                sc = block[0]
            gen.append(sc[i])
            imp.extend(np.delete(sc, i))
    return np.array(gen), np.array(imp)


# --------------------------------------------------------------------------- plots
def plots(out: Path, single, fused: dict, robust: dict, prod_key: str):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    g1, i1 = single
    g3, i3 = fused[prod_key]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4))
    for ax, (name, g, i) in zip(axes, [("1 image", g1, i1), (prod_key, g3, i3)]):
        ax.hist(i, bins=80, alpha=.6, density=True, label="imposteurs", color="#d9534f")
        ax.hist(g, bins=60, alpha=.6, density=True, label="authentiques", color="#2e8b57")
        ax.axvline(T_STD, color="k", ls="--", lw=1, label=f"seuil LOW/HIGH {T_STD:.2f}")
        ax.axvline(T_CRIT, color="#7a1f1f", ls=":", lw=1.4, label=f"seuil CRITICAL {T_CRIT:.2f}")
        ax.set_title(f"Visage (SFace) : {name}"); ax.set_xlabel("score cosinus"); ax.legend(fontsize=8)
    fig.tight_layout(); fig.savefig(out / "distributions.png", dpi=130); plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 5.5))
    curves = {"1 image": single, **fused}
    curves.update({f"Dégradé : {k}": v for k, v in robust.items()})
    for name, (g, i) in curves.items():
        _, far, frr = roc(g, i, 3001)
        ax.plot(np.clip(far, 1e-5, 1), np.clip(frr, 1e-5, 1), label=f"{name} (EER {eer(g, i)[0]*100:.2f} %)",
                ls=":" if name.startswith("Dégradé") else "-", lw=1 if name.startswith("Dégradé") else 1.6)
    ax.set_xscale("log"); ax.set_yscale("log"); ax.set_xlim(1e-5, 1); ax.set_ylim(1e-4, 1)
    ax.set_xlabel("FAR (taux de fausses acceptations)"); ax.set_ylabel("FRR (taux de faux rejets)")
    ax.grid(True, which="both", alpha=.3); ax.legend(fontsize=7)
    ax.set_title("Courbes DET : visage, fusion multi-instance, robustesse")
    fig.tight_layout(); fig.savefig(out / "det.png", dpi=130); plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 4))
    for name, (g, i), c in [("1 image", single, "#1f77b4"), (prod_key, (g3, i3), "#ff7f0e")]:
        ts, far, frr = roc(g, i)
        ax.plot(ts, far, color=c, label=f"FAR ({name})"); ax.plot(ts, frr, color=c, ls="--", label=f"FRR ({name})")
    ax.axvline(T_STD, color="k", ls="--", lw=1, label="seuil LOW/HIGH")
    ax.axvline(T_CRIT, color="#7a1f1f", ls=":", lw=1.4, label="seuil CRITICAL")
    ax.set_yscale("log"); ax.set_ylim(1e-5, 1); ax.set_xlim(0.1, 0.8); ax.set_xlabel("seuil (cosinus)")
    ax.set_title("Visage : FAR / FRR en fonction du seuil"); ax.legend(fontsize=7); ax.grid(alpha=.3)
    fig.tight_layout(); fig.savefig(out / "thresholds.png", dpi=130); plt.close(fig)


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lfw", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "evaluation")
    ap.add_argument("--face-subjects", type=int, default=150)
    ap.add_argument("--enrol", type=int, default=3)
    ap.add_argument("--probes", type=int, default=6)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if not face_engine.available:
        sys.exit("Face models missing: python scripts/download_models.py")
    t0 = time.time()
    k = settings.MULTI_FRAME_TOP_K
    prod_key = f"Top-{k} sur 6 (production)"
    res: dict = {"config": {"face_subjects": args.face_subjects, "enrol": args.enrol, "probes": args.probes,
                            "seed": 42, "threshold_std": T_STD, "threshold_critical": T_CRIT,
                            "multi_frame_top_k": k}}

    # -- baseline: one probe image ---------------------------------------------------------
    print("[face] extracting LFW embeddings…", flush=True)
    face_s, fta = load_face(args.lfw, args.face_subjects, args.enrol, args.probes)
    fg, fi = score_sets(face_s)
    res["face"] = summary("visage, 1 image", fg, fi) | {"subjects": len(face_s), "fta": round(fta, 4)}
    print(json.dumps(res["face"], indent=1, ensure_ascii=False))

    # -- multi-instance fusion -------------------------------------------------------------
    print("[fusion multi-instance]…", flush=True)
    fused = {"Moyenne de 2 images": fused_sets(face_s, 2, "mean"),
             "Moyenne de 3 images": fused_sets(face_s, 3, "mean"),
             prod_key: fused_sets(face_s, k, "topk", n_window=6),
             "Max sur 6": fused_sets(face_s, 1, "max", n_window=6)}
    res["fusion"] = {name: summary(name, g, i) for name, (g, i) in fused.items()}
    for name, d in res["fusion"].items():
        print(f"  {name:28s} EER {d['eer']*100:.3f} %  FAR@{T_STD} {d['std_far']*100:.4f} %  "
              f"FRR@{T_STD} {d['std_frr']*100:.2f} %  FRR@{T_CRIT} {d['critical_frr']*100:.2f} %", flush=True)

    # -- threshold sweep -------------------------------------------------------------------
    gT, iT = fused[prod_key]
    res["threshold_sweep"] = []
    for t in np.round(np.arange(0.30, 0.561, 0.02), 2):
        a = rates(fg, fi, t)
        b = rates(gT, iT, t)
        res["threshold_sweep"].append({"thr": float(t), "far_1img": round(a[0], 6), "frr_1img": round(a[1], 4),
                                       "far_top3": round(b[0], 6), "frr_top3": round(b[1], 4)})

    # -- per-subject dispersion ('goats' / 'lambs') ----------------------------------------
    T = np.stack([s["template"] for s in face_s])
    per = []
    for i, s in enumerate(face_s):
        if not s["probes"]:
            continue
        sims = np.stack(s["probes"]) @ T.T
        per.append({"name": s["name"], "gen_mean": float(sims[:, i].mean()),
                    "frr": float(np.mean(sims[:, i] < T_STD)),
                    "imp_max": float(np.delete(sims, i, 1).max())})
    gm = np.array([p["gen_mean"] for p in per])
    res["per_subject"] = {
        "subjects": len(per), "gen_mean_p5": round(float(np.percentile(gm, 5)), 4),
        "gen_mean_median": round(float(np.median(gm)), 4),
        "subjects_with_rejections": int(sum(p["frr"] > 0 for p in per)),
        "worst_subject_frr": round(max(p["frr"] for p in per), 4),
        "subjects_with_impostor_probe_above_std": int(sum(p["imp_max"] >= T_STD for p in per)),
    }

    # -- robustness ------------------------------------------------------------------------
    print("[robustness]…", flush=True)
    res["robustness_face"], robust = {}, {}
    for name, fn in DEGRADE_FACE.items():
        for s in face_s:
            s["deg"] = [e for e in (face_embed(fn(im)) for im in s["probe_imgs"]) if e is not None]
        n_probe = sum(len(s["probe_imgs"]) for s in face_s)
        n_ok = sum(len(s["deg"]) for s in face_s)
        g, i = score_sets(face_s, "deg")
        robust[name] = (g, i)
        far, frr = rates(g, i, T_STD)
        res["robustness_face"][name] = {"fta": round(1 - n_ok / n_probe, 4), "eer": round(eer(g, i)[0], 4),
                                        "far_config": round(far, 6), "frr_config": round(frr, 4)}

    np.savez_compressed(args.out / "scores.npz", face_gen=fg, face_imp=fi, top3_gen=gT, top3_imp=iT)
    plots(args.out, (fg, fi), fused, robust, prod_key)
    res["elapsed_s"] = round(time.time() - t0, 1)
    (args.out / "results.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k_: res[k_] for k_ in ("threshold_sweep", "per_subject", "robustness_face")},
                     indent=1, ensure_ascii=False))
    print(f"[done] {res['elapsed_s']} s -> {args.out}")


if __name__ == "__main__":
    main()
