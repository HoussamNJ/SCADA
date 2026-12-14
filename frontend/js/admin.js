"use strict";
(async function () {
  const me = await bootPage("users:manage");
  if (!me) return;
  const roles = await api("/api/admin/roles");
  $("#role-select").append(...roles.map(r => el("option", { value: r.value }, r.label)));
  const roleLabel = Object.fromEntries(roles.map(r => [r.value, r.label]));

  // ---- users ---------------------------------------------------------------
  async function loadUsers() {
    const users = await api("/api/admin/users");
    const tb = $("#users"); tb.innerHTML = "";
    for (const u of users) {
      const act = el("div", { class: "row" });
      const btn = (label, cls, fn) => act.append(el("button", { class: `sm ${cls || ""}`, onclick: fn }, label));
      const self = u.id === me.id;
      if (u.biometric_role && u.status !== "revoked") btn("Enrôler", "primary", () => openEnrol(u));
      if (!self && u.status === "active" || !self && u.status === "pending_enrolment") btn("Suspendre", "", () => act_(u, "suspend", true));
      if (!self && u.status === "suspended") btn("Réactiver", "ok", () => act_(u, "reactivate"));
      if (!self && u.locked) btn("Déverrouiller", "ok", () => act_(u, "unlock"));
      if (!self && u.status !== "revoked") btn("Révoquer", "danger", () => act_(u, "revoke", true));
      if (!self && u.status === "revoked" && !u.username.startsWith("erased-")) btn("Effacer", "danger", async () => {
        if (!confirm("Effacer définitivement l'identité (anonymisation) ?")) return;
        await api(`/api/admin/users/${u.id}`, { method: "DELETE" }); toast("Identité effacée"); loadUsers();
      });
      tb.append(el("tr", {},
        el("td", {}, u.id), el("td", { class: "mono" }, u.username), el("td", {}, u.display_name),
        el("td", {}, roleLabel[u.role] || u.role),
        el("td", {}, badge(STATUS_FR[u.status] || u.status, `st-${u.status}`), u.locked ? badge("verrouillé", "st-revoked") : ""),
        el("td", { class: "small" }, u.biometric_role ? (u.templates.map(t => t.modality === "fingerprint"
          ? "empreinte digitale" : `${t.modality} (q=${t.quality}, n=${t.samples})`).join(", ") || "aucun") : el("span", { class: "muted" }, "non requis")),
        el("td", { class: "small" }, u.clearance_expires_at ? fmtDate(u.clearance_expires_at).split(" ")[0] : "—"),
        el("td", {}, act)));
    }
  }

  async function act_(u, action, needReason) {
    let body;
    if (needReason) {
      const reason = prompt(`Motif (${action}) pour ${u.username} :`, action === "revoke" ? "Fin d'habilitation" : "");
      if (reason === null) return;
      body = { reason };
    }
    try {
      const r = await api(`/api/admin/users/${u.id}/${action}`, { method: "POST", body });
      toast(action === "revoke" ? `Révoqué : ${r.templates_deleted} gabarit(s) détruit(s), ${r.sessions_revoked} session(s) fermée(s)` : "Action effectuée");
      loadUsers();
    } catch (e) { toast(e.message, "err"); }
  }

  // ---- enrolment wizard -------------------------------------------------------
  async function openEnrol(u) {
    const box = $("#enrol");
    box.classList.remove("hidden"); box.innerHTML = "";
    const notice = await api("/api/privacy/notice");
    const status = el("div", { class: "small" });
    const refreshStatus = async () => {
      const fresh = await api(`/api/admin/users/${u.id}`);
      status.innerHTML = "";
      status.append("Statut : ", badge(STATUS_FR[fresh.status], `st-${fresh.status}`), " · Note d'information : ",
        fresh.notice_version === notice.version ? badge("acquittée", "st-active") : badge("à remettre", "st-pending_enrolment"),
        " · Gabarits : ", fresh.templates.map(t => t.modality).join(", ") || "aucun");
      return fresh;
    };

    // step 1 - information (law 09-08)
    const ackBtn = el("button", { class: "primary" }, "L'opérateur a reçu et lu la note");
    ackBtn.addEventListener("click", async () => { await api(`/api/admin/users/${u.id}/notice`, { method: "POST" }); toast("Information enregistrée"); refreshStatus(); });

    // step 2 - face
    const video = el("video", { playsinline: true, muted: true, autoplay: true });
    const hud = el("div", { class: "hud" }, "Caméra arrêtée");
    const thumbs = el("div", { class: "thumbs" });
    const camBtn = el("button", {}, "Activer la caméra");
    const faceBtn = el("button", { class: "primary", disabled: true }, "Capturer 5 vues de face");
    const faceOut = el("div", { class: "small" });
    camBtn.addEventListener("click", async () => { try { await Media.startCamera(video); hud.textContent = "Visage de face, bien éclairé"; faceBtn.disabled = false; } catch (e) { toast(e.message, "err"); } });
    faceBtn.addEventListener("click", async () => {
      faceBtn.disabled = true; thumbs.innerHTML = ""; faceOut.textContent = "";
      const frames = await Media.burst(video, 5, 450, (i, f) => { hud.textContent = `Capture ${i + 1}/5 — restez face caméra`; thumbs.append(el("img", { src: f, alt: "" })); });
      hud.textContent = "Extraction du gabarit…";
      try {
        const r = await api(`/api/admin/users/${u.id}/enrol/face`, { method: "POST", body: { frames } });
        faceOut.className = "alert ok small"; faceOut.textContent = `Gabarit visage enregistré (chiffré) : ${r.samples} vues, qualité ${r.quality}, cohérence ${r.intra_similarity}. Images détruites.`;
        hud.textContent = "✔ Visage enrôlé"; refreshStatus(); loadUsers();
      } catch (e) { faceOut.className = "alert err small"; faceOut.textContent = e.message; hud.textContent = "Échec — recommencez"; }
      faceBtn.disabled = false;
    });

    const fingerprintFile = Media.fingerprintInput();
    const fingerprintOut = el("div", { class: "hidden" });
    const importFingerprint = el("button", { class: "primary", onclick: async () => {
      importFingerprint.disabled = true;
      try {
        const fingerprint = await Media.readFingerprint(fingerprintFile.files[0]);
        await api(`/api/admin/users/${u.id}/enrol/fingerprint`, { method: "POST", body: { fingerprint } });
        fingerprintOut.className = "alert ok small";
        fingerprintOut.textContent = "Gabarit d’empreinte enregistré et chiffré.";
        await Promise.all([refreshStatus(), loadUsers()]);
      } catch (e) { showError(fingerprintOut, e); }
      finally { fingerprintFile.value = ""; importFingerprint.disabled = false; }
    } }, "Enregistrer l’empreinte");

    const delBtn = (modality, label) => el("button", { class: "sm danger", onclick: async () => {
      if (!confirm(`Supprimer le gabarit ${label} ?`)) return;
      try {
        await api(`/api/admin/users/${u.id}/templates/${modality}`, { method: "DELETE" });
        toast("Gabarit supprimé");
        await Promise.all([refreshStatus(), loadUsers()]);
      } catch (e) { toast(e.message, "err"); }
    } }, `Supprimer gabarit ${label}`);

    box.append(
      el("div", { class: "row between" }, el("h2", {}, `Enrôlement — ${u.display_name} (${u.username})`),
        el("button", { class: "sm", onclick: () => { Media.stopCamera(); box.classList.add("hidden"); } }, "Fermer")),
      status,
      el("div", { class: "grid g3" },
        el("div", { class: "stack" }, el("h3", {}, "1 · Information préalable (art. 5 loi 09-08)"),
          el("div", { class: "small muted" }, notice.purpose), el("div", { class: "small" }, "Conservation : ", notice.retention.biometric_templates),
          el("div", { class: "small" }, "Échantillons bruts : ", notice.retention.raw_samples), el("div", { class: "small" }, notice.rights),
          el("a", { href: "privacy.html?public=1", target: "_blank", class: "small" }, "Note complète"), ackBtn),
        el("div", { class: "stack" }, el("h3", {}, "2 · Visage"), el("div", { class: "cam" }, video, el("div", { class: "guide" }), hud),
          el("div", { class: "row" }, camBtn, faceBtn), thumbs, faceOut),
        el("div", { class: "stack" }, el("h3", {}, "2 · Empreinte digitale"),
          el("label", {}, "Scan d’empreinte (PNG ou BMP)", fingerprintFile), importFingerprint, fingerprintOut)),
      el("div", { class: "small" }, "Le premier gabarit active le compte. Les commandes CRITICAL exigent un visage enrôlé et un code TOTP."),
      el("div", { class: "row" }, delBtn("face", "visage"), delBtn("fingerprint", "empreinte")));
    refreshStatus();
    box.scrollIntoView({ behavior: "smooth" });
  }

  // ---- create user ------------------------------------------------------------
  $("#create").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target), msg = $("#create-msg");
    try {
      const u = await api("/api/admin/users", { method: "POST", body: {
        username: f.get("username"), display_name: f.get("display_name"), role: f.get("role"),
        initial_password: f.get("initial_password"), clearance_days: Number(f.get("clearance_days")) || null } });
      msg.className = "alert ok small"; msg.textContent = `Identité créée (#${u.id}, ${STATUS_FR[u.status]}).`;
      e.target.reset(); loadUsers();
      if (u.biometric_role) openEnrol(u);
    } catch (err) { showError(msg, err); }
  });

  // ---- workstations ------------------------------------------------------------
  async function loadWs() {
    const local = await Workstation.info().catch(() => null);
    $("#ws-local").innerHTML = "";
    $("#ws-local").append(local ? el("div", { class: "alert ok" }, `Ce navigateur est le poste « ${local.name} » (clé ${local.fingerprint.slice(0, 12)}…, non exportable).`)
      : el("div", { class: "alert warn" }, "Ce navigateur n'est pas un poste de contrôle."));
    const list = await api("/api/admin/workstations");
    const tb = $("#ws-list"); tb.innerHTML = "";
    list.forEach(w => tb.append(el("tr", {}, el("td", {}, w.name), el("td", { class: "mono small" }, w.fingerprint.slice(0, 16)),
      el("td", {}, w.active ? badge("actif", "st-active") : badge("révoqué", "st-revoked")),
      el("td", {}, w.active ? el("button", { class: "sm danger", onclick: async () => { await api(`/api/admin/workstations/${w.id}/revoke`, { method: "POST" }); if (local && local.id === w.id) await Workstation.forget(); loadWs(); } }, "Révoquer") : ""))));
  }
  $("#ws-register").addEventListener("click", async () => {
    const name = $("#ws-name").value.trim();
    if (!name) return toast("Nommez le poste", "warn");
    try {
      const { pair, spkiB64 } = await Workstation.createKey();
      const r = await api("/api/admin/workstations", { method: "POST", body: { name, public_key_spki: spkiB64 } });
      await Workstation.save(r.id, r.name, r.fingerprint, pair);
      toast("Poste enregistré : la clé privée reste dans ce navigateur."); loadWs();
    } catch (e) { toast(e.message, "err"); }
  });
  $("#retention").addEventListener("click", async () => {
    const r = await api("/api/admin/retention/run", { method: "POST" });
    $("#retention-out").textContent = `Purgé : ${r.challenges} défis, ${r.consumed_tokens} jetons, ${r.sessions} sessions, ${r.audit_events} évènements d'audit.`;
  });
  $("#reload").addEventListener("click", loadUsers);
  loadUsers(); loadWs();
})();
