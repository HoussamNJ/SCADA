"use strict";
(async function () {
  const isPublic = new URLSearchParams(location.search).get("public") && !Session.token;
  const n = await api("/api/privacy/notice");
  const box = $("#notice");
  const line = (k, v) => el("div", {}, el("b", {}, k + " : "), v);
  box.append(line("Responsable", n.controller), line("Finalité", n.purpose), line("Base légale", n.legal_basis),
    line("Autorisation CNDP", n.cndp_authorisation), line("Mode", n.mode),
    el("div", {}, el("b", {}, "Données traitées :"), el("ul", {}, n.data.map(d => el("li", {}, d)))),
    el("div", {}, el("b", {}, "Jamais collecté / conservé :"), " ", n.not_collected.join(", ")),
    el("div", {}, el("b", {}, "Conservation :"), el("ul", {}, Object.entries(n.retention).map(([k, v]) => el("li", {}, `${k} : ${v}`)))),
    line("Destinataires", n.recipients), line("Vos droits", n.rights), line("Sécurité", n.security),
    el("div", { class: "muted" }, "Version ", n.version));
  if (isPublic) return;

  const me = await bootPage("self:read");
  if (!me) return;
  $("#security").classList.remove("hidden");
  if (me.must_change_password) $("#pwd-banner").classList.remove("hidden");
  const totpState = () => { $("#totp-state").innerHTML = ""; $("#totp-state").append(me.totp_enabled ? badge("TOTP actif", "st-active") : badge("TOTP non configuré", "st-pending_enrolment")); };
  totpState();

  $("#pwd").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target), msg = $("#pwd-msg");
    try {
      await api("/api/auth/password", { method: "POST", body: { current_password: f.get("current"), new_password: f.get("new") } });
      msg.className = "alert ok small"; msg.textContent = "Mot de passe mis à jour."; e.target.reset();
      $("#pwd-banner").classList.add("hidden"); me.must_change_password = false; Session.setUser(me);
    } catch (err) { showError(msg, err); }
  });
  $("#totp-begin").addEventListener("click", async () => {
    const r = await api("/api/auth/totp/enrol", { method: "POST" });
    $("#qr").innerHTML = r.qr_svg;   // SVG generated server-side by segno (trusted)
    $("#secret").textContent = `Clé : ${r.secret}`;
    $("#totp-setup").classList.remove("hidden");
  });
  $("#totp-confirm").addEventListener("click", async () => {
    try {
      await api("/api/auth/totp/confirm", { method: "POST", body: { code: $("#totp-code").value.trim() } });
      toast("TOTP activé"); $("#totp-setup").classList.add("hidden"); $("#qr").innerHTML = ""; $("#secret").textContent = "";
      me.totp_enabled = true; totpState();
    } catch (e) { toast(e.message, "err"); }
  });

  const d = await api("/api/privacy/me");
  $("#mydata").classList.remove("hidden");
  const mine = $("#mine");
  mine.append(
    el("div", {}, el("b", {}, "Identité : "), `${d.identity.display_name} (${d.identity.username}) — ${d.identity.role_label} — ${STATUS_FR[d.identity.status]}`),
    el("div", {}, el("b", {}, "Habilitation jusqu'au : "), d.identity.clearance_expires_at ? fmtDate(d.identity.clearance_expires_at) : "—"),
    el("div", {}, el("b", {}, "Gabarits (métadonnées uniquement, contenus chiffrés) : "),
      d.templates.length ? el("ul", {}, d.templates.map(t => el("li", {}, `${t.modality} — modèle ${t.model_version}, ${t.dim} dimensions, qualité ${t.quality}, enrôlé le ${fmtDate(t.created_at)}`))) : "aucun"),
    el("h3", {}, "Mes 50 derniers évènements"),
    el("table", {}, el("tbody", {}, d.recent_events.map(e => el("tr", {}, el("td", { class: "mono" }, e.ts.slice(0, 19).replace("T", " ")), el("td", {}, e.event), el("td", { class: `out-${e.outcome}` }, e.outcome))))));
})();
