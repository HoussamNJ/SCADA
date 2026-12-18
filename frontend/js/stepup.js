// Step-up (adaptive) authentication modal: challenge -> face burst with random head-turn
// liveness (+ TOTP for CRITICAL) -> workstation signature -> verify -> execute.
"use strict";

const StepUp = {
  async run(action, params, user) {
    let ch;
    try { ch = await api("/api/stepup/challenge", { method: "POST", body: { action, params } }); }
    catch (e) { toast(e.message, "err"); return null; }
    const t0 = Date.now();
    const ui = this._modal(ch);
    const state = { frames: [], method: ui.biometricMethod.value || "face" };

    return new Promise((resolve) => {
      const close = (val) => { Media.stopCamera(); ui.root.remove(); resolve(val); };
      ui.cancel.addEventListener("click", () => close(null));

      const setMethod = () => {
        state.method = ui.degraded.checked ? "totp" : (ui.biometricMethod.value || "face");
        ui.degradedBox.classList.toggle("hidden", !ui.degraded.checked);
        ui.methodChoice.classList.toggle("hidden", ui.degraded.checked);
        const usesFace = state.method === "face" || state.method === "fusion";
        const usesPrint = state.method === "fingerprint" || state.method === "fusion";
        ui.faceSec.classList.toggle("hidden", !usesFace);
        ui.fingerprintSec.classList.toggle("hidden", !usesPrint);
        if (ui.fingerprintOtpBox) ui.fingerprintOtpBox.classList.toggle("hidden", state.method !== "fingerprint");
        if (!usesFace) {
          Media.stopCamera();
          state.frames = [];
          ui.thumbs.replaceChildren();
          ui.camStart.disabled = false;
          ui.capture.disabled = true;
          ui.hud.textContent = "Caméra arrêtée";
        }
      };
      ui.degraded.addEventListener("change", setMethod);
      ui.biometricMethod.addEventListener("change", setMethod);
      setMethod();

      // ---- face capture with liveness ----------------------------------------
      ui.camStart.addEventListener("click", async () => {
        try {
          ui.camStart.disabled = true;
          await Media.startCamera(ui.video);
          ui.hud.textContent = "Regardez la caméra, visage dans l'ovale";
          ui.capture.disabled = false;
        } catch (e) { toast("Caméra : " + e.message, "err"); ui.camStart.disabled = false; }
      });
      ui.capture.addEventListener("click", async () => {
        ui.capture.disabled = true; ui.thumbs.innerHTML = ""; state.frames = [];
        const add = (f) => { state.frames.push(f); ui.thumbs.append(el("img", { src: f, alt: "" })); };
        for (const n of ["3", "2", "1"]) { ui.hud.textContent = `Regardez la caméra… ${n}`; await sleep(600); }
        add(Media.grab(ui.video)); await sleep(300); add(Media.grab(ui.video));
        // the preview is mirrored, so turning to your LEFT shoulder moves your face to the LEFT of the screen
        const arrow = ch.liveness.action === "turn_left" ? "⬅ ÉPAULE GAUCHE" : "ÉPAULE DROITE ➡";
        ui.hud.textContent = arrow + " — gardez la position";
        await sleep(300);
        // 6 frames over ~2 s: leaves room for reaction time, the turn must show on >= 2 of them
        for (let i = 0; i < 6; i++) { add(Media.grab(ui.video)); await sleep(350); }
        ui.hud.textContent = "Revenez de face";
        await sleep(800);
        add(Media.grab(ui.video)); await sleep(300); add(Media.grab(ui.video));
        ui.hud.textContent = `✔ ${state.frames.length} images capturées`;
        ui.capture.disabled = false; ui.capture.textContent = "Recommencer la capture";
      });

      // ---- submit -----------------------------------------------------------
      ui.submit.addEventListener("click", async () => {
        const method = state.method;
        const usesFace = method === "face" || method === "fusion";
        const usesPrint = method === "fingerprint" || method === "fusion";
        const frames = usesFace ? state.frames : [];
        const file = usesPrint ? ui.fingerprintFile.files[0] : null;
        const otpInput = ch.otp_required ? ui.otpCrit : method === "totp" ? ui.otp :
          method === "fingerprint" && ch.level === "HIGH" ? ui.fingerprintOtp : null;
        const otp = otpInput?.value.trim() || null;
        if (usesFace && frames.length === 0) return toast("Capturez d'abord le visage.", "warn");
        if (usesPrint && !file) return toast("Choisissez un scan d'empreinte.", "warn");
        if (ch.otp_required && !otp) return toast("Commande critique : saisissez votre code TOTP.", "warn");
        if (otpInput && !otp) return toast("Saisissez votre code TOTP.", "warn");
        let fingerprint;
        if (file) {
          ui.submit.disabled = true;
          try { fingerprint = await Media.readFingerprint(file, ch.fingerprint_max_bytes); }
          catch (e) { ui.submit.disabled = false; return toast(e.message, "err"); }
        }
        ui.submit.disabled = true; ui.result.innerHTML = ""; ui.result.append(el("div", { class: "alert" }, "Vérification en cours…"));
        try {
          const ts = ch.server_time + Math.round((Date.now() - t0) / 1000);
          const body = { challenge_id: ch.challenge_id, nonce: ch.nonce, ts, frames, fingerprint, otp };
          const ws = await Workstation.info();
          if (ws) {
            // the signature covers every sample sent: face frames, then the fingerprint scan
            const digest = await samplesDigest(fingerprint ? [...frames, `fingerprint:${fingerprint}`] : frames);
            const msg = ["SCADA-BIOAUTH-v1", ch.challenge_id, ch.nonce, ch.action, ch.params_hash, String(user.id), String(ts), digest].join("|");
            const s = await Workstation.sign(msg);
            body.workstation_id = s.id; body.signature = s.signature;
          }
          const res = await api("/api/stepup/verify", { method: "POST", body });
          this._renderResult(ui.result, res);
          if (res.granted) {
            const exec = await api("/api/scada/commands", { method: "POST", body: { action, params: ch.params }, headers: { "X-StepUp-Token": res.step_up_token } });
            ui.result.append(el("div", { class: "alert ok" }, `Commande exécutée${exec.degraded ? " (MODE DÉGRADÉ, journalisé)" : ""}.`));
            Media.stopCamera();
            ui.cancel.textContent = "Fermer";
            ui.cancel.onclick = () => close(exec);
          } else {
            ui.result.append(el("div", { class: "row" }, el("button", { class: "primary", onclick: () => { close(null); StepUp.run(action, params, user); } }, "Nouveau défi")));
          }
        } catch (e) {
          ui.result.innerHTML = "";
          ui.result.append(el("div", { class: "alert err" }, e.message));
          if (e.details && e.details.face) this._renderResult(ui.result, { face: e.details.face, factors: [] });
          ui.result.append(el("div", { class: "row" }, el("button", { class: "primary", onclick: () => { close(null); StepUp.run(action, params, user); } }, "Nouveau défi")));
        }
      });
    });
  },

  _modal(ch) {
    const video = el("video", { playsinline: true, muted: true, autoplay: true });
    const hud = el("div", { class: "hud" }, "Caméra arrêtée");
    const ui = {};
    ui.video = video; ui.hud = hud;
    ui.camStart = el("button", {}, "Activer la caméra");
    ui.capture = el("button", { class: "primary", disabled: true }, "Lancer le défi visage");
    ui.thumbs = el("div", { class: "thumbs" });
    ui.degraded = el("input", { type: "checkbox", id: "deg" });
    ui.otp = el("input", { inputmode: "numeric", maxlength: "6", placeholder: "Code TOTP à 6 chiffres" });
    ui.otpCrit = el("input", { inputmode: "numeric", maxlength: "6", placeholder: "Code TOTP à 6 chiffres", autocomplete: "one-time-code" });
    ui.biometricMethod = el("select", {},
      !ch.fusion_required && (ch.face_available || !ch.fingerprint_available) ? el("option", { value: "face" }, "Visage") : null,
      ch.fusion_available ? el("option", { value: "fusion" }, "Visage + empreinte (fusion des scores)") : null,
      ch.fingerprint_available ? el("option", { value: "fingerprint" }, "Empreinte digitale") : null);
    ui.methodChoice = el("label", { class: "stack" }, "Méthode biométrique", ui.biometricMethod);
    ui.fingerprintFile = Media.fingerprintInput();
    ui.fingerprintOtp = el("input", { inputmode: "numeric", maxlength: "6", placeholder: "Code à 6 chiffres",
      autocomplete: "one-time-code" });
    ui.fingerprintOtpBox = ch.level === "HIGH" ? (ch.otp_available ? el("label", {}, "Code TOTP (mode dégradé)", ui.fingerprintOtp)
      : el("div", { class: "alert warn small" }, "Activez le TOTP dans « Mes données » pour utiliser l’empreinte seule en HIGH.")) : null;
    ui.fingerprintSec = el("div", { class: "stack hidden" },
      el("h3", {}, "Empreinte digitale"),
      el("label", {}, "Nouvelle capture (PNG ou BMP)", ui.fingerprintFile),
      ui.fingerprintOtpBox);
    ui.submit = el("button", { class: "primary" }, "Signer et vérifier");
    ui.cancel = el("button", {}, "Annuler");
    ui.result = el("div", { class: "stack" });
    ui.degradedBox = el("div", { class: "card stack hidden" },
      el("div", { class: "small" }, ch.level === "LOW"
        ? "Méthode alternative : code TOTP à la place du visage."
        : "Mode dégradé : visage impossible (masque, éclairage, caméra en panne). La décision sera marquée « dégradée » dans le journal d'audit."),
      ch.otp_available ? ui.otp : el("div", { class: "alert warn small" }, "Aucun TOTP enrôlé sur votre compte (voir « Mes données »)."));

    const paramsTxt = Object.entries(ch.params).map(([k, v]) => `${k} = ${v}`).join(", ") || "—";
    ui.faceSec = el("div", { class: "stack" },
      el("h3", {}, "1 · Visage + vivacité"),
      el("div", { class: "cam" }, video, el("div", { class: "guide" }), hud),
      el("div", { class: "row" }, ui.camStart, ui.capture), ui.thumbs,
      el("div", { class: "small muted" }, "Défi aléatoire : ", el("b", {}, ch.liveness.instruction)));
    ui.otpSec = ch.otp_required ? el("div", { class: "stack" },
      el("h3", {}, "2 · Code TOTP (facteur de possession)"),
      el("div", { class: "small muted" }, ch.fusion_required
        ? "Commande critique : fusion visage vivant + empreinte digitale ET code TOTP exigés. Pas de mode dégradé."
        : "Commande critique : le visage vivant ET un code TOTP sont exigés. Pas de mode dégradé."),
      ch.otp_available ? ui.otpCrit : el("div", { class: "alert err small" }, "Aucun TOTP enrôlé : activez-le dans « Mes données » avant toute commande critique.")) : null;

    ui.root = el("div", { class: "modal" }, el("div", { class: "box stack" },
      el("div", { class: "row between" },
        el("div", {}, el("h1", {}, ch.label), el("div", { class: "small muted" }, "Paramètres : ", el("span", { class: "mono" }, paramsTxt))),
        badge(ch.level, `lvl-${ch.level}`)),
      el("div", { class: "alert small" }, "Exigence : ", ch.requirements, " — défi à usage unique, expire dans ", String(ch.expires_in), " s."),
      ch.otp_required ? null : el("div", { class: "row small" }, ui.degraded, el("label", { for: "deg" },
        ch.level === "LOW" ? "Utiliser le TOTP à la place du visage" : "Mode dégradé : visage indisponible (TOTP)")),
      ch.otp_required ? null : ui.degradedBox,
      ch.fingerprint_available || ch.fusion_available ? ui.methodChoice : null,
      el("div", { class: ch.otp_required ? "grid g2" : "stack" }, ui.faceSec, ui.otpSec),
      ch.fingerprint_available || ch.fusion_available ? ui.fingerprintSec : null,
      el("div", { class: "row" }, ui.submit, ui.cancel),
      ui.result));
    $("#modal-root").append(ui.root);
    return ui;
  },

  _renderResult(box, r) {
    box.innerHTML = "";
    if (r.reason) box.append(el("div", { class: `alert ${r.granted ? "ok" : "err"}` }, (r.granted ? "ACCÈS ACCORDÉ — " : "ACCÈS REFUSÉ — ") + r.reason));
    const bar = (label, score, thr, extra) => el("div", { class: "score" },
      el("div", {}, label),
      (() => { const b = el("div", { class: "bar" }); const fill = el("div"); fill.style.width = `${Math.max(0, Math.min(1, score)) * 100}%`; const tick = el("i"); tick.style.left = `${thr * 100}%`; b.append(fill, tick); return b; })(),
      el("div", { class: "mono" }, score.toFixed(3), extra || ""));
    const card = el("div", { class: "card stack small" });
    const m = r.face;
    const yawLine = (yaw) => {
      if (!yaw || !yaw.length) return null;
      // + = turned to the user's LEFT, - = to the RIGHT; the challenge needs >= 0.17 one way, then back
      return el("div", { class: "muted mono" }, "Rotation par image (+ gauche / − droite, ±0,17 requis) : ",
        yaw.map(y => (y > 0 ? "+" : "") + y.toFixed(2)).join("  "));
    };
    if (m && !m.acquired) {
      card.append(el("div", { class: "alert warn" }, `Visage : ${m.error}`));
      const y = yawLine(m.yaw); if (y) card.append(y);
    } else if (m) {
      card.append(bar("Visage", m.score, m.threshold, m.match ? " ✔" : " ✘"));
      card.append(el("div", { class: "muted" }, `Score = moyenne des ${Math.min(3, m.frontal_frames)} meilleures images de face nettes et entières (${m.frames} analysées) · seuil ${m.threshold} · vivacité : ${m.liveness ? "OK" : "échec"} (${m.liveness_reason})`));
      const y = yawLine(m.yaw); if (y) card.append(y);
    }
    if (r.fingerprint) {
      card.append(el("div", { class: "small" },
        `Empreinte digitale · ${r.fingerprint.matches} points appariés` +
        (r.fusion ? "." : ` (minimum ${r.fingerprint.minimum}).`)));
    }
    if (r.fusion) {
      const thr = r.level === "CRITICAL" ? r.fusion.threshold_critical : r.fusion.threshold;
      card.append(bar("Fusion visage + empreinte", r.fusion.score, thr, r.fusion.score >= thr ? " ✔" : " ✘"));
      card.append(el("div", { class: "muted" }, `Score fusionné = somme pondérée des scores normalisés (visage ${r.fusion.face_score}, empreinte ${r.fusion.fingerprint_matches} points) · seuil ${thr}`));
    }
    if (r.factors && r.factors.length) card.append(el("div", { class: "muted" }, "Facteurs validés : ", el("span", { class: "mono" }, r.factors.join(", "))));
    (r.warnings || []).forEach(w => card.append(el("div", { class: "alert warn" }, w)));
    box.append(card);
  },
};
