"""Multimodal evaluation: face (SFace) + fingerprint (RootSIFT) score-level fusion.

    python scripts/evaluate_fusion.py --lfw data/datasets/lfw --fvc data/datasets/fvc

Uses the production code paths: app.biometrics.face (via scripts/evaluate.face_embed),
app.biometrics.fingerprint.extract / count_matches (one enrolment impression, as in
enrolment_service) and app.biometrics.fusion.fuse (the rule called by the API).

Data (public, research use)
  * LFW (faces): identities with >= 10 photos. Template = mean of 3 photos, 7 probe photos.
  * FVC2002 / FVC2004 sets B (fingerprints): 6 sets x 10 fingers x 8 impressions.
    Template = impression 1, probes = impressions 2..8 (TIF converted to PNG in memory).

Chimeric subjects. No public database holds the face AND the fingerprint of the same people,
so each finger is paired with one LFW identity (virtual subject). This assumes the two
modalities are independent, the usual hypothesis in multimodal evaluation (Ross & Jain).
Several random pairings are drawn to show that the result does not hinge on one assignment.

Protocol
  * 60 virtual subjects x 7 probes = 420 genuine attempts. Impostor attempt = probe k of
    subject j presented against the template of subject i (i != j, zero-effort impostor).
  * Calibration / test split by FINGER (fingers 1-5 of every FVC set vs fingers 6-10), so no
    finger, no face identity and no score appears on both sides. Bounds, weight and thresholds
    are fitted on the calibration fold only, then frozen and measured on the test fold.
    The swapped split (calibrate on B, test on A) is reported as a stability check.
  * An acquisition failure (FTA) on a probe rejects the attempt, for every method.

Outputs: docs/evaluation/fusion_results.json, FUSION_RESULTATS.md and fusion_*.png.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from app.biometrics import fingerprint  # noqa: E402
from app.biometrics.fusion import FusionParams, fuse  # noqa: E402
from app.config import settings  # noqa: E402
from app.core.errors import AcquisitionError  # noqa: E402

N_IMPR, N_PROBE, N_ENROL_FACE = 8, 7, 3
TARGET_FAR = 0.001          # standard operating point (LOW / HIGH)
SETS = ["fvc2002_DB1_B", "fvc2002_DB2_B", "fvc2002_DB3_B", "fvc2004_DB1_B", "fvc2004_DB2_B", "fvc2004_DB3_B"]
FP_VARIANTS = ("base", "partielle")


# ============================================================ fingerprint (worker side)
def _partial(img):
    """Partial contact: only the upper 55 % of the probe impression reaches the sensor."""
    out = np.full_like(img, 255)
    h = img.shape[0]
    out[: int(h * 0.55)] = img[: int(h * 0.55)]
    return out


def _png(img) -> bytes:
    return cv2.imencode(".png", img)[1].tobytes()


def extract_set(args):
    """Extract the 80 impressions of one FVC set; probes also in degraded form. Saves to cache."""
    zpath, cache = args
    name = Path(zpath).stem
    out = {}
    with zipfile.ZipFile(zpath) as z:
        files = sorted(n for n in z.namelist() if n.lower().endswith((".tif", ".bmp")))
        for n in files:
            stem = Path(n).stem                       # e.g. 101_3
            finger, impr = (int(x) for x in stem.split("_"))
            img = cv2.imdecode(np.frombuffer(z.read(n), np.uint8), cv2.IMREAD_GRAYSCALE)
            for variant in FP_VARIANTS:
                if variant != "base" and impr == 1:
                    continue                          # templates are never degraded
                src = img if variant == "base" else _partial(img)
                try:
                    feat = fingerprint.extract(_png(src))
                except AcquisitionError:
                    feat = np.zeros((0, fingerprint.FEATURE_WIDTH), np.float32)   # FTA
                out[f"{variant}|{finger}|{impr}"] = feat.astype(np.float32)
    np.savez(Path(cache) / f"{name}.npz", **out)
    return name


def _load(cache, name):
    with np.load(Path(cache) / f"{name}.npz") as d:
        return {k: d[k] for k in d.files}


def match_block(args):
    """Templates of set A (impression 1) against all probes of set B, for one variant."""
    cache, set_a, set_b, variant = args
    fa, fb = _load(cache, set_a), _load(cache, set_b)
    res = {}
    for fi in range(101, 111):
        tpl = fa.get(f"base|{fi}|1")
        for fj in range(101, 111):
            for impr in range(2, N_IMPR + 1):
                probe = fb.get(f"{variant}|{fj}|{impr}")
                if tpl is None or probe is None or len(tpl) == 0 or len(probe) == 0:
                    res[(fi, fj, impr)] = -1                      # FTE / FTA
                else:
                    res[(fi, fj, impr)] = fingerprint.count_matches(tpl, probe)
    return set_a, set_b, variant, res


# ============================================================ metrics
def far_frr(gen, imp, gen_ok, imp_ok, thr):
    fa = int(np.sum((imp >= thr) & imp_ok))
    fr = int(np.sum(~((gen >= thr) & gen_ok)))
    return fa / len(imp), fr / len(gen), fa, fr


def _curve_scores(s, ok):
    return np.where(ok, s, -np.inf)


def roc(gen, imp, gen_ok, imp_ok):
    g, i = _curve_scores(gen, gen_ok), _curve_scores(imp, imp_ok)
    ts = np.unique(np.concatenate([g[np.isfinite(g)], i[np.isfinite(i)]]))
    ts = np.concatenate([ts, [ts[-1] + 1e-9]])
    gs, is_ = np.sort(g), np.sort(i)
    far = 1 - np.searchsorted(is_, ts, side="left") / len(i)
    frr = np.searchsorted(gs, ts, side="left") / len(g)
    return ts, far, frr


def eer(gen, imp, gen_ok, imp_ok):
    ts, far, frr = roc(gen, imp, gen_ok, imp_ok)
    k = int(np.argmin(np.abs(far - frr)))
    return float((far[k] + frr[k]) / 2), float(ts[k])


def thr_at_far(gen, imp, gen_ok, imp_ok, target):
    """Lowest threshold whose FAR <= target (thus the lowest FRR under that constraint)."""
    ts, far, frr = roc(gen, imp, gen_ok, imp_ok)
    k = int(np.where(far <= target)[0][0])
    return float(ts[k]), float(frr[k])


def _binom_cdf(k, n, p):
    from math import exp, lgamma, log
    if p <= 0:
        return 1.0
    if p >= 1:
        return 0.0 if k < n else 1.0
    return sum(exp(lgamma(n + 1) - lgamma(j + 1) - lgamma(n - j + 1) + j * log(p) + (n - j) * log(1 - p))
               for j in range(k + 1))


def safe_upper95(k, n):
    """Exact one-sided 95 % upper bound (Clopper-Pearson) of a rate with k errors out of n.
    For k = 0 it is close to the 'rule of three' (3 / n)."""
    lo, hi = k / n, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if _binom_cdf(k, n, mid) > 0.05:
            lo = mid
        else:
            hi = mid
    return hi


# ============================================================ assembling attempts
def build_subjects(rng, faces, n_subj):
    """Random pairing finger <-> LFW identity. Fold A = fingers 101-105, fold B = 106-110."""
    ids = rng.permutation(len(faces))[:n_subj]
    fingers = [(s, f) for s in SETS for f in range(101, 111)]
    return [{"set": s, "finger": f, "face": int(ids[k]), "fold": "A" if f <= 105 else "B"}
            for k, (s, f) in enumerate(fingers)]


def attempts(subjects, faces, fp, fold, fp_variant="base", face_key="probes"):
    """Arrays of genuine / impostor attempts inside one fold."""
    subs = [s for s in subjects if s["fold"] == fold]
    out = {"gen": {"face": [], "fp": [], "face_ok": [], "fp_ok": [], "same_set": [], "fp_spoof": []},
           "imp": {"face": [], "fp": [], "face_ok": [], "fp_ok": [], "same_set": [], "fp_spoof": []}}
    for ci in subs:                                   # claimed identity (template)
        tface = faces[ci["face"]]["template"]
        for pj in subs:                               # presented subject (probe)
            kind = "gen" if pj is ci else "imp"
            fblock = fp[(ci["set"], pj["set"], fp_variant)]
            for k in range(N_PROBE):
                pe = faces[pj["face"]][face_key][k]
                m = fblock[(ci["finger"], pj["finger"], k + 2)]
                d = out[kind]
                d["face"].append(float(tface @ pe) if pe is not None else -1.0)
                d["face_ok"].append(pe is not None)
                d["fp"].append(float(max(m, 0)))
                d["fp_ok"].append(m >= 0)
                d["same_set"].append(ci["set"] == pj["set"])
                # fingerprint spoof: the impostor presents a fake of the VICTIM's finger. Upper
                # bound: the fake scores like a genuine impression of that finger (probe k).
                gm = fp[(ci["set"], ci["set"], fp_variant)][(ci["finger"], ci["finger"], k + 2)]
                d["fp_spoof"].append(float(max(gm, 0)))
    return {k: {kk: np.array(vv) for kk, vv in v.items()} for k, v in out.items()}


def calibrate(cal):
    """Normalisation bounds, weight and thresholds, from the calibration fold only."""
    g, i = cal["gen"], cal["imp"]
    gok, iok = g["face_ok"] & g["fp_ok"], i["face_ok"] & i["fp_ok"]
    # robust min-max: impostor median -> 0, genuine median -> 1 (clipped)
    face_lo, face_hi = float(np.median(i["face"][i["face_ok"]])), float(np.median(g["face"][g["face_ok"]]))
    fp_lo, fp_hi = float(np.median(i["fp"][i["fp_ok"]])), float(np.median(g["fp"][g["fp_ok"]]))
    weights = np.round(np.arange(0, 1.0001, 0.05), 2)
    sweep = []
    for w in weights:
        p = FusionParams(face_lo, face_hi, fp_lo, fp_hi, float(w))
        gs, is_ = fused(g, p), fused(i, p)
        e, _ = eer(gs, is_, gok, iok)
        _, frr = thr_at_far(gs, is_, gok, iok, TARGET_FAR)
        sweep.append({"w": float(w), "eer": e, "frr_at_far": frr})
    best = min(sweep, key=lambda r: (r["frr_at_far"], r["eer"], abs(r["w"] - 0.5)))
    p = FusionParams(face_lo, face_hi, fp_lo, fp_hi, best["w"])
    gs, is_ = fused(g, p), fused(i, p)
    thr_std, _ = thr_at_far(gs, is_, gok, iok, TARGET_FAR)
    # CRITICAL: above max(w, 1-w), so that neither modality alone, even with a perfect
    # normalised score, can reach it: both the face AND the fingerprint must contribute.
    thr_crit = max(round(max(best["w"], 1 - best["w"]) + 0.01, 4), thr_std)
    # thresholds for the alternative score rules, same FAR target on calibration
    alt = {}
    for rule in ("sum", "max", "min"):
        a, b = rule_scores(g, p, rule), rule_scores(i, p, rule)
        alt[rule] = thr_at_far(a, b, gok, iok, TARGET_FAR)[0]
    # face floor for LOW/HIGH fusion: face threshold at FAR <= 1 % on calibration impostors.
    # The face is the modality protected by liveness: it must at least weakly agree, so that a
    # fake fingerprint presented with any face cannot pass on the fingerprint score alone.
    face_floor = round(thr_at_far(g["face"], i["face"], g["face_ok"], i["face_ok"], 0.01)[0], 2)
    return {"params": p, "thr_std": round(thr_std, 4), "thr_crit": round(thr_crit, 4), "face_floor": face_floor,
            "sweep": sweep, "alt_thr": alt}


def norm_pair(d, p):
    nf = np.clip((d["face"] - p.face_lo) / (p.face_hi - p.face_lo), 0, 1)
    nm = np.clip((d["fp"] - p.fp_lo) / (p.fp_hi - p.fp_lo), 0, 1)
    return nf, nm


def fused(d, p):
    # identical to app.biometrics.fusion.fuse, vectorised (checked against it in main())
    nf, nm = norm_pair(d, p)
    return p.w_face * nf + (1 - p.w_face) * nm


def rule_scores(d, p, rule):
    nf, nm = norm_pair(d, p)
    return {"sum": (nf + nm) / 2, "max": np.maximum(nf, nm), "min": np.minimum(nf, nm)}[rule]


def decision_rules(cal_res):
    """Every method as a decision function (face, fp, face_ok, fp_ok) -> accepted."""
    p, F, M = cal_res["params"], settings.FACE_THRESHOLD, fingerprint.MIN_MATCHES
    t_std, t_crit, floor = cal_res["thr_std"], cal_res["thr_crit"], cal_res["face_floor"]

    def fz(face, fp_):
        return fused({"face": face, "fp": fp_}, p)

    def rs(rule, face, fp_):
        return rule_scores({"face": face, "fp": fp_}, p, rule)

    alt = cal_res["alt_thr"]
    return [
        ("Visage seul (seuil 0,40)", "unimodal", lambda f, m, fo, mo: (f >= F) & fo, "face"),
        (f"Empreinte seule (seuil {M})", "unimodal", lambda f, m, fo, mo: (m >= M) & mo, "fp"),
        (f"Fusion pondérée (w={p.w_face:.2f}) sans plancher", "score",
         lambda f, m, fo, mo: (fz(f, m) >= t_std) & fo & mo, "fused"),
        (f"Fusion pondérée + plancher visage {floor:.2f} (LOW/HIGH)", "score",
         lambda f, m, fo, mo: (fz(f, m) >= t_std) & (f >= floor) & fo & mo, None),
        (f"Fusion pondérée, seuil critique {t_crit:.2f} + visage >= 0,40", "score",
         lambda f, m, fo, mo: (fz(f, m) >= t_crit) & (f >= F) & fo & mo, None),
        ("Fusion somme simple (w=0,5)", "score", lambda f, m, fo, mo: (rs("sum", f, m) >= alt["sum"]) & fo & mo, "sum"),
        ("Fusion règle max", "score", lambda f, m, fo, mo: (rs("max", f, m) >= alt["max"]) & fo & mo, "max"),
        ("Fusion règle min", "score", lambda f, m, fo, mo: (rs("min", f, m) >= alt["min"]) & fo & mo, "min"),
        ("Décision ET (visage ET empreinte)", "decision", lambda f, m, fo, mo: (f >= F) & (m >= M) & fo & mo, None),
        ("Décision OU (visage OU empreinte)", "decision", lambda f, m, fo, mo: ((f >= F) & fo) | ((m >= M) & mo), None),
    ]


def methods(test, cal_res):
    """Every method at its operating point on the test fold: zero-effort impostors, plus the
    fingerprint-spoof scenario (impostor's own face + fake of the victim's finger)."""
    p = cal_res["params"]
    g, i = test["gen"], test["imp"]
    gok, iok = g["face_ok"] & g["fp_ok"], i["face_ok"] & i["fp_ok"]
    curves = {"face": (g["face"], i["face"], g["face_ok"], i["face_ok"]),
              "fp": (g["fp"], i["fp"], g["fp_ok"], i["fp_ok"]),
              "fused": (fused(g, p), fused(i, p), gok, iok)}
    for rule in ("sum", "max", "min"):
        curves[rule] = (rule_scores(g, p, rule), rule_scores(i, p, rule), gok, iok)
    rows = []
    for name, kind, dec, curve in decision_rules(cal_res):
        gacc = dec(g["face"], g["fp"], g["face_ok"], g["fp_ok"])
        iacc = dec(i["face"], i["fp"], i["face_ok"], i["fp_ok"])
        sacc = dec(i["face"], i["fp_spoof"], i["face_ok"], np.ones_like(i["fp_ok"]))
        fa, fr, sa = int(iacc.sum()), int((~gacc).sum()), int(sacc.sum())
        r = {"method": name, "kind": kind, "far": fa / len(iacc), "frr": fr / len(gacc),
             "false_accepts": fa, "false_rejects": fr, "far_upper95": safe_upper95(fa, len(iacc)),
             "spoof_accepts": sa, "spoof_far": sa / len(sacc),
             "genuine": int(len(gacc)), "impostor": int(len(iacc))}
        if curve:
            r["eer"] = eer(*curves[curve])[0]
        rows.append(r)
    return rows


# ============================================================ plots
C = {"face": "#257de0", "fp": "#f47230", "fus": "#00b894", "alt1": "#6a4ce2", "alt2": "#ee7fac",
     "alt3": "#f2a600", "gen": "#00b894", "imp": "#ec4647", "ink": "#191919", "ink2": "#666666",
     "grid": "#e6e6e6"}


def _style(plt):
    plt.rcParams.update({"font.size": 10, "axes.edgecolor": C["ink2"], "axes.labelcolor": C["ink"],
                         "xtick.color": C["ink2"], "ytick.color": C["ink2"], "axes.grid": True,
                         "grid.color": C["grid"], "grid.linewidth": 0.8, "axes.spines.top": False,
                         "axes.spines.right": False, "legend.frameon": False, "lines.linewidth": 2,
                         "figure.dpi": 150, "savefig.dpi": 150, "savefig.bbox": "tight"})


def plots(out, test, cal, cal_res, rows, robust, pairing_stats):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _style(plt)
    p = cal_res["params"]
    g, i = test["gen"], test["imp"]
    files = []

    # 1. fingerprint score distributions
    fig, ax = plt.subplots(figsize=(7.5, 4))
    bins = np.concatenate([np.arange(0, 30, 1), np.logspace(np.log10(30), np.log10(max(g["fp"].max(), 31) + 1), 25)])
    for vals, col, lab in ((i["fp"][i["fp_ok"]], C["imp"], "Imposteurs"), (g["fp"][g["fp_ok"]], C["gen"], "Authentiques")):
        cnt, edges = np.histogram(vals, bins=bins)
        nz = cnt > 0
        ax.bar(edges[:-1][nz], cnt[nz], width=np.diff(edges)[nz], align="edge", color=col, alpha=0.75,
               label=f"{lab} (n={len(vals)})")
    ax.axvline(fingerprint.MIN_MATCHES, color=C["ink"], ls="--", lw=1.2)
    ax.text(fingerprint.MIN_MATCHES * 1.08, ax.get_ylim()[1] * 0.9, f"seuil = {fingerprint.MIN_MATCHES}", color=C["ink"])
    ax.set_xscale("symlog", linthresh=30)
    ax.set_xlim(0, bins[-1])
    ax.set_yscale("log")
    ax.set_xlabel("Correspondances RootSIFT validées (RANSAC)")
    ax.set_ylabel("Nombre de comparaisons (log)")
    ax.set_title("Empreinte : distribution des scores (FVC2002/2004, pli de test)", loc="left")
    ax.legend()
    files.append(_save(fig, out, "fusion_fp_distributions.png", plt))

    # 2. normalised score scatter with decision line
    fig, ax = plt.subplots(figsize=(6.5, 6))
    nf_i, nm_i = norm_pair(i, p)
    nf_g, nm_g = norm_pair(g, p)
    jit = np.random.default_rng(0)
    j = lambda n: jit.uniform(-0.008, 0.008, n)  # noqa: E731 - jitter to show clipped stacks
    ok_i, ok_g = i["face_ok"] & i["fp_ok"], g["face_ok"] & g["fp_ok"]
    ax.scatter(nf_i[ok_i] + j(ok_i.sum()), nm_i[ok_i] + j(ok_i.sum()), s=9, color=C["imp"], alpha=0.35,
               label=f"Imposteurs (n={int(ok_i.sum())})", linewidths=0)
    ax.scatter(nf_g[ok_g] + j(ok_g.sum()), nm_g[ok_g] + j(ok_g.sum()), s=12, color=C["gen"], alpha=0.6,
               label=f"Authentiques (n={int(ok_g.sum())})", linewidths=0)
    xs = np.linspace(0, 1, 50)
    for thr, ls, lab in ((cal_res["thr_std"], "--", "seuil standard"), (cal_res["thr_crit"], ":", "seuil critique")):
        ys = (thr - p.w_face * xs) / (1 - p.w_face) if p.w_face < 1 else None
        if ys is not None:
            m = (ys >= -0.02) & (ys <= 1.02)
            ax.plot(xs[m], ys[m], color=C["ink"], ls=ls, lw=1.4, label=f"{lab} (S = {thr:.2f})")
    nfloor = (cal_res["face_floor"] - p.face_lo) / (p.face_hi - p.face_lo)
    ax.axvline(nfloor, color=C["alt1"], ls="-.", lw=1.4, label=f"plancher visage (cos = {cal_res['face_floor']:.2f})")
    ax.set_xlim(-0.03, 1.03); ax.set_ylim(-0.03, 1.03)
    ax.set_xlabel("Score visage normalisé"); ax.set_ylabel("Score empreinte normalisé")
    ax.set_title(f"Espace des scores normalisés (w visage = {p.w_face:.2f})", loc="left")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=2, fontsize=8.5)
    files.append(_save(fig, out, "fusion_scatter.png", plt))

    # 3. DET curves
    fig, ax = plt.subplots(figsize=(7, 5.5))
    gok, iok = g["face_ok"] & g["fp_ok"], i["face_ok"] & i["fp_ok"]
    curves = [("Visage seul", g["face"], i["face"], g["face_ok"], i["face_ok"], C["face"], (0, (1, 1.5))),
              ("Empreinte seule", g["fp"], i["fp"], g["fp_ok"], i["fp_ok"], C["fp"], "-"),
              (f"Fusion somme pondérée (w={p.w_face:.2f})", fused(g, p), fused(i, p), gok, iok, C["fus"], "-"),
              ("Fusion règle max", rule_scores(g, p, "max"), rule_scores(i, p, "max"), gok, iok, C["alt1"], (0, (5, 4))),
              ("Fusion règle min", rule_scores(g, p, "min"), rule_scores(i, p, "min"), gok, iok, C["alt3"], "--")]
    floor_far, floor_frr = 0.5 / len(i["face"]), 0.5 / len(g["face"])
    for name, a, b, ao, bo, col, ls in curves:
        _, far, frr = roc(a, b, ao, bo)
        e = eer(a, b, ao, bo)[0]
        ax.plot(np.maximum(far, floor_far) * 100, np.maximum(frr, floor_frr) * 100, color=col, ls=ls,
                label=f"{name}  EER = {e * 100:.2f} %", drawstyle="steps-post")
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlim(floor_far * 100 * 0.8, 100); ax.set_ylim(floor_frr * 100 * 0.8, 100)
    ax.axvline(TARGET_FAR * 100, color=C["ink2"], lw=1, ls=":")
    ax.text(TARGET_FAR * 100 * 1.1, 60, "FAR 0,1 %", color=C["ink2"])
    ax.set_xlabel("FAR (%) - échelle log"); ax.set_ylabel("FRR (%) - échelle log")
    ax.set_title("Courbes DET, pli de test (valeurs nulles portées au plancher 0,5/n)", loc="left")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=2, fontsize=8.5)
    ax.text(0.30, 0.38, "Visage seul et règle max\nsont presque superposés", transform=ax.transAxes, ha="left",
            fontsize=8, color=C["ink2"])
    files.append(_save(fig, out, "fusion_det.png", plt))

    # 4. weight sweep (calibration fold)
    fig, ax = plt.subplots(figsize=(7, 4))
    w = [r["w"] for r in cal_res["sweep"]]
    ax.plot(w, [r["eer"] * 100 for r in cal_res["sweep"]], color=C["fus"], marker="o", ms=4, label="EER")
    ax.plot(w, [r["frr_at_far"] * 100 for r in cal_res["sweep"]], color=C["alt1"], marker="s", ms=4,
            label="FRR à FAR <= 0,1 %")
    ax.axvline(p.w_face, color=C["ink"], ls="--", lw=1.2)
    ax.text(p.w_face + 0.01, ax.get_ylim()[1] * 0.92, f"w retenu = {p.w_face:.2f}", color=C["ink"])
    ax.set_xlabel("Poids du visage w  (0 = empreinte seule, 1 = visage seul)")
    ax.set_ylabel("Taux (%)")
    ax.set_title("Choix du poids de fusion (pli de calibration)", loc="left")
    ax.legend()
    files.append(_save(fig, out, "fusion_weight.png", plt))

    # 5. FAR / FRR vs fused threshold (test fold)
    fig, ax = plt.subplots(figsize=(7, 4))
    gs, is_ = fused(g, p), fused(i, p)
    ts = np.linspace(0, 1, 401)
    far = [np.mean((is_ >= t) & iok) * 100 for t in ts]
    frr = [np.mean(~((gs >= t) & gok)) * 100 for t in ts]
    ax.plot(ts, far, color=C["imp"], label="FAR")
    ax.plot(ts, frr, color=C["fp"], label="FRR")
    for thr, lab in ((cal_res["thr_std"], "std"), (cal_res["thr_crit"], "critique")):
        ax.axvline(thr, color=C["ink"], ls="--", lw=1)
        ax.text(thr + 0.008, 85, f"{lab}\n{thr:.2f}", color=C["ink"], fontsize=8.5)
    ax.set_xlabel("Seuil sur le score fusionné S"); ax.set_ylabel("Taux (%)")
    ax.set_title("FAR et FRR selon le seuil de fusion (pli de test)", loc="left")
    ax.legend(loc="center right")
    files.append(_save(fig, out, "fusion_thresholds.png", plt))

    # 6. method comparison at operating points
    keep = rows
    fig, axes = plt.subplots(3, 1, figsize=(9, 12.5))
    names = [r["method"] for r in keep]
    y = np.arange(len(keep))
    for ax, key, col, title in ((axes[0], "frr", C["fp"], "FRR (%) - rejets à tort"),
                                (axes[1], "far", C["imp"], "FAR (%) - imposteurs « zéro effort »"),
                                (axes[2], "spoof_far", C["alt1"], "Acceptation (%) - fausse empreinte de la victime + visage de l'imposteur")):
        vals = [r[key] * 100 for r in keep]
        ax.barh(y, vals, color=col, height=0.6)
        for yy, v, r in zip(y, vals, keep):
            cnt = {"frr": r["false_rejects"], "far": r["false_accepts"], "spoof_far": r["spoof_accepts"]}[key]
            tot = r["genuine"] if key == "frr" else r["impostor"]
            ax.text(v + max(vals) * 0.02 + 0.01, yy, f"{v:.2f} %  ({cnt}/{tot})", va="center", fontsize=7.5, color=C["ink"])
        ax.set_title(title, loc="left"); ax.grid(axis="y", visible=False); ax.set_axisbelow(True)
        ax.set_xlim(0, max(vals) * 1.45 + 0.05)
    for ax in axes:
        ax.set_yticks(y); ax.set_yticklabels(names, fontsize=8.5); ax.invert_yaxis()
    fig.suptitle("Comparaison des méthodes au point de fonctionnement (pli de test)", x=0.01, ha="left")
    files.append(_save(fig, out, "fusion_comparison.png", plt))

    # 7. robustness
    fig, ax = plt.subplots(figsize=(8, 4.2))
    labels = list(robust.keys())
    x = np.arange(len(labels))
    bw = 0.26
    series = (("face", "Visage seul", C["face"]), ("fp", "Empreinte seule", C["fp"]), ("fusion", "Fusion pondérée + plancher", C["fus"]))
    for k, (key, lab, col) in enumerate(series):
        vals = [robust[l][key]["frr"] * 100 for l in labels]
        bars = ax.bar(x + (k - 1) * bw, vals, bw * 0.92, color=col, label=lab)
        for b_, v in zip(bars, vals):
            ax.text(b_.get_x() + b_.get_width() / 2, v + 0.6, f"{v:.1f}", ha="center", fontsize=7.5, color=C["ink"])
    ax.set_xticks(x); ax.set_xticklabels(labels, fontsize=8.5)
    ax.set_ylabel("FRR (%) au seuil de production")
    ax.set_title("Robustesse : FRR sous dégradation d'une modalité (pli de test)", loc="left")
    ax.grid(axis="x", visible=False); ax.set_axisbelow(True); ax.legend()
    files.append(_save(fig, out, "fusion_robustness.png", plt))

    # 8. stability over random pairings (dot plot, one column per pairing)
    fig, ax = plt.subplots(figsize=(8, 3.6))
    n = len(pairing_stats["face"])
    xs = np.arange(1, n + 1)
    ax.vlines(xs, np.array(pairing_stats["fusion"]) * 100, np.array(pairing_stats["face"]) * 100,
              color=C["grid"], lw=2, zorder=1)
    ax.scatter(xs, np.array(pairing_stats["face"]) * 100, s=42, color=C["face"], zorder=3,
               label=f"Visage seul (moyenne {np.mean(pairing_stats['face']) * 100:.2f} %)",
               edgecolors="white", linewidths=1.5)
    ax.scatter(xs, np.array(pairing_stats["fusion"]) * 100, s=42, color=C["fus"], marker="D", zorder=4,
               label=f"Fusion somme pondérée (moyenne {np.mean(pairing_stats['fusion']) * 100:.2f} %)",
               edgecolors="white", linewidths=1.5)
    ax.set_xticks(xs)
    ax.set_xlabel("Appariement aléatoire visage/empreinte n°")
    ax.set_ylabel("EER test (%)")
    ax.set_title(f"Stabilité sur {n} appariements aléatoires (pli de test)", loc="left")
    ax.legend(loc="upper right", fontsize=8.5)
    ax.set_ylim(-0.08, max(max(pairing_stats["face"]), max(pairing_stats["fusion"])) * 100 * 1.35)
    files.append(_save(fig, out, "fusion_pairings.png", plt))
    return files


def _save(fig, out, name, plt):
    fig.tight_layout()
    fig.savefig(out / name)
    plt.close(fig)
    return name


# ============================================================ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lfw", type=Path, default=ROOT / "data/datasets/lfw")
    ap.add_argument("--fvc", type=Path, default=ROOT / "data/datasets/fvc")
    ap.add_argument("--out", type=Path, default=ROOT / "docs/evaluation")
    ap.add_argument("--cache", type=Path, default=ROOT / "data/datasets/fvc_cache")
    ap.add_argument("--pairings", type=int, default=20)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    a.cache.mkdir(parents=True, exist_ok=True)
    a.out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    # ---- fingerprints: extraction then all-vs-all (template set x probe set) matching
    todo = [(str(a.fvc / f"{s}.zip"), str(a.cache)) for s in SETS if not (a.cache / f"{s}.npz").exists()]
    with ProcessPoolExecutor(a.workers) as ex:
        for name in ex.map(extract_set, todo):
            print("extracted", name, f"{time.time() - t0:.0f}s", flush=True)
    fta = {"base": [0, 0], "partielle": [0, 0]}
    fte = 0
    for s in SETS:
        d = _load(a.cache, s)
        for f in range(101, 111):
            fte += int(len(d[f"base|{f}|1"]) == 0)
            for v in FP_VARIANTS:
                for impr in range(2, N_IMPR + 1):
                    fta[v][0] += int(len(d[f"{v}|{f}|{impr}"]) == 0)
                    fta[v][1] += 1
    blocks_file = a.cache / "matches.json"
    fp = {}
    if blocks_file.exists():
        for k, v in json.loads(blocks_file.read_text()).items():
            sa, sb, var = k.split("|")
            fp[(sa, sb, var)] = {tuple(int(x) for x in kk.split(",")): vv for kk, vv in v.items()}
    tasks = [(str(a.cache), sa, sb, v) for v in FP_VARIANTS for sa in SETS for sb in SETS if (sa, sb, v) not in fp]
    if tasks:
        with ProcessPoolExecutor(a.workers) as ex:
            for n, (sa, sb, v, res) in enumerate(ex.map(match_block, tasks), 1):
                fp[(sa, sb, v)] = res
                print(f"matched {n}/{len(tasks)} {sa} x {sb} [{v}] {time.time() - t0:.0f}s", flush=True)
        blocks_file.write_text(json.dumps({"|".join(k): {",".join(map(str, kk)): vv for kk, vv in v.items()}
                                           for k, v in fp.items()}))

    # ---- faces: identities with >= 10 photos, template = mean of 3, 7 probes (+ degraded probes)
    from evaluate import DEGRADE_FACE, face_embed  # production face engine
    from app.biometrics.face import l2n
    people = sorted([p for p in a.lfw.iterdir() if p.is_dir() and len(list(p.glob("*.jpg"))) >= N_ENROL_FACE + N_PROBE],
                    key=lambda p: p.name)
    face_deg = {"occultation (masque)": DEGRADE_FACE["occultation bas du visage (masque)"],
                "flou (σ=2,5)": DEGRADE_FACE["flou (gaussien σ=2.5)"]}
    faces, face_fta, face_total, face_fte = [], 0, 0, 0
    deg_fta = {k: 0 for k in face_deg}
    for p in people:
        files = sorted(p.glob("*.jpg"))[: N_ENROL_FACE + N_PROBE]
        imgs = [cv2.imread(str(f)) for f in files]
        enrol = [e for e in (face_embed(im) for im in imgs[:N_ENROL_FACE]) if e is not None]
        if len(enrol) < 2:
            face_fte += 1
            continue
        probes = [face_embed(im) for im in imgs[N_ENROL_FACE:]]
        face_total += len(probes)
        face_fta += sum(e is None for e in probes)
        rec = {"name": p.name, "template": l2n(np.mean(enrol, 0)), "probes": probes}
        for k, fn in face_deg.items():
            rec[k] = [face_embed(fn(im)) for im in imgs[N_ENROL_FACE:]]
            deg_fta[k] += sum(e is None for e in rec[k])
        faces.append(rec)
    print(f"faces: {len(faces)} identities usable, {time.time() - t0:.0f}s", flush=True)

    # ---- check that the vectorised rule is the production one
    p_chk = FusionParams(0.1, 0.6, 2.0, 80.0, 0.4)
    dchk = {"face": np.array([0.05, 0.3, 0.9]), "fp": np.array([0.0, 40.0, 300.0])}
    assert np.allclose(fused(dchk, p_chk), [fuse(f, m, p_chk) for f, m in zip(dchk["face"], dchk["fp"])])

    # ---- random pairings; the first one (seed 42) is the reference reported in detail
    rng = np.random.default_rng(42)
    n_subj = len(SETS) * 10
    pairing_stats = {"face": [], "fp": [], "fusion": [], "fusion_frr": [], "fusion_far": []}
    ref = None
    for r in range(a.pairings):
        subjects = build_subjects(rng, faces, n_subj)
        folds = {f: attempts(subjects, faces, fp, f) for f in ("A", "B")}
        cal_res = calibrate(folds["A"])
        test = folds["B"]
        g, i = test["gen"], test["imp"]
        gok, iok = g["face_ok"] & g["fp_ok"], i["face_ok"] & i["fp_ok"]
        pr = cal_res["params"]
        pairing_stats["face"].append(eer(g["face"], i["face"], g["face_ok"], i["face_ok"])[0])
        pairing_stats["fp"].append(eer(g["fp"], i["fp"], g["fp_ok"], i["fp_ok"])[0])
        pairing_stats["fusion"].append(eer(fused(g, pr), fused(i, pr), gok, iok)[0])
        fl = (g["face"] >= cal_res["face_floor"]), (i["face"] >= cal_res["face_floor"])
        fa_, fr_, _, _ = far_frr(fused(g, pr), fused(i, pr), gok & fl[0], iok & fl[1], cal_res["thr_std"])
        pairing_stats["fusion_frr"].append(fr_)
        pairing_stats["fusion_far"].append(fa_)
        if r == 0:
            ref = (subjects, folds, cal_res)
    subjects, folds, cal_res = ref
    test, cal = folds["B"], folds["A"]
    rows = methods(test, cal_res)
    swap_cal = calibrate(folds["B"])
    swap_rows = methods(folds["A"], swap_cal)

    # ---- robustness: one modality degraded on the probes (templates untouched), test fold
    pr = cal_res["params"]

    def op_point(d):
        g, i = d["gen"], d["imp"]
        gok, iok = g["face_ok"] & g["fp_ok"], i["face_ok"] & i["fp_ok"]
        F, M = settings.FACE_THRESHOLD, fingerprint.MIN_MATCHES
        res = {}
        for key, ga, ia in (
                ("face", (g["face"] >= F) & g["face_ok"], (i["face"] >= F) & i["face_ok"]),
                ("fp", (g["fp"] >= M) & g["fp_ok"], (i["fp"] >= M) & i["fp_ok"]),
                ("fusion", (fused(g, pr) >= cal_res["thr_std"]) & (g["face"] >= cal_res["face_floor"]) & gok,
                 (fused(i, pr) >= cal_res["thr_std"]) & (i["face"] >= cal_res["face_floor"]) & iok)):
            res[key] = {"frr": float(np.mean(~ga)), "far": float(np.mean(ia)), "false_rejects": int((~ga).sum()),
                        "false_accepts": int(ia.sum()), "genuine": int(len(ga)), "impostor": int(len(ia))}
        return res

    robust = {"nominal": op_point(test)}
    for k in face_deg:
        robust[f"visage : {k}"] = op_point(attempts(subjects, faces, fp, "B", face_key=k))
    robust["empreinte partielle (55 %)"] = op_point(attempts(subjects, faces, fp, "B", fp_variant="partielle"))

    files = plots(a.out, test, cal, cal_res, rows, robust, pairing_stats)

    # ---- within-sensor only check (impostor finger from the same FVC set)
    i = test["imp"]
    same = i["same_set"]
    fp_same = {"impostor_same_set": int(same.sum()),
               "false_accepts_same_set": int(((i["fp"] >= fingerprint.MIN_MATCHES) & i["fp_ok"] & same).sum()),
               "max_impostor_fp_same_set": float(i["fp"][same].max()),
               "max_impostor_fp_cross_set": float(i["fp"][~same].max())}

    def ps(v):
        v = np.array(v)
        return {"mean": float(v.mean()), "std": float(v.std()), "min": float(v.min()), "max": float(v.max())}

    res = {
        "protocol": {
            "face_dataset": "LFW, identities with >= 10 photos", "face_identities_usable": len(faces),
            "face_fte_identities": face_fte, "face_probe_fta": f"{face_fta}/{face_total}",
            "fp_dataset": "FVC2002 DB1-3 B + FVC2004 DB1-3 B (6 x 10 fingers x 8 impressions)",
            "fp_fte_templates": fte, "fp_probe_fta": {k: f"{v[0]}/{v[1]}" for k, v in fta.items()},
            "face_degraded_fta": {k: f"{v}/{face_total}" for k, v in deg_fta.items()},
            "virtual_subjects": n_subj, "probes_per_subject": N_PROBE,
            "split": "fold A = fingers 101-105 of every set (calibration), fold B = 106-110 (test)",
            "pairings": a.pairings, "seed": 42, "target_far_std": TARGET_FAR,
        },
        "calibration": {"face_lo": round(pr.face_lo, 4), "face_hi": round(pr.face_hi, 4),
                        "fp_lo": pr.fp_lo, "fp_hi": pr.fp_hi, "w_face": pr.w_face,
                        "threshold": cal_res["thr_std"], "threshold_critical": cal_res["thr_crit"],
                        "face_floor": cal_res["face_floor"],
                        "alt_thresholds": {k: round(v, 4) for k, v in cal_res["alt_thr"].items()},
                        "weight_sweep": cal_res["sweep"]},
        "test": rows,
        "swapped_split_test": swap_rows,
        "swapped_split_calibration": {"w_face": swap_cal["params"].w_face, "threshold": swap_cal["thr_std"],
                                      "face_floor": swap_cal["face_floor"],
                                      "threshold_critical": swap_cal["thr_crit"],
                                      "face_lo": swap_cal["params"].face_lo, "face_hi": swap_cal["params"].face_hi,
                                      "fp_lo": swap_cal["params"].fp_lo, "fp_hi": swap_cal["params"].fp_hi},
        "robustness": robust,
        "fp_within_sensor_check": fp_same,
        "pairings_eer": {k: ps(v) for k, v in pairing_stats.items()},
        "figures": files,
        "runtime_s": round(time.time() - t0, 1),
    }
    (a.out / "fusion_results.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    for r in rows:
        print(f"{r['method']:<60} FAR {r['far']*100:6.3f}% ({r['false_accepts']}/{r['impostor']})  "
              f"FRR {r['frr']*100:6.2f}% ({r['false_rejects']}/{r['genuine']})  SPOOF {r['spoof_accepts']}  "
              f"EER {r.get('eer', float('nan'))*100:.2f}%")
    print("robust", json.dumps(robust, indent=0)[:1500])
    print("pairings", json.dumps(res["pairings_eer"]))
    print("within", fp_same, "runtime", res["runtime_s"])


if __name__ == "__main__":
    main()
