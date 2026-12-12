"use strict";
(async function () {
  const user = await bootPage("scada:read");
  if (!user) return;
  let catalog = null;

  // ---- workstation status -------------------------------------------------
  const ws = await Workstation.info().catch(() => null);
  const wsBox = $("#ws-status");
  if (ws) { wsBox.className = "alert ok small"; wsBox.textContent = `Poste de contrôle : ${ws.name} · clé ${ws.fingerprint.slice(0, 12)}…`; }
  else { wsBox.className = "alert warn small"; wsBox.textContent = "Navigateur non enregistré comme poste de contrôle : seules les consultations sont possibles."; }

  if (user.biometric_role && user.status !== "active") {
    $("main").prepend(el("div", { class: "alert warn" }, "Votre enrôlement biométrique n'est pas terminé : les commandes sont indisponibles. Contactez l'administrateur sécurité."));
  }

  // ---- live state ---------------------------------------------------------
  async function refresh() {
    try {
      const s = await api("/api/scada/state");
      render(s);
    } catch (e) { $("#updated").textContent = "Erreur de lecture : " + e.message; }
  }

  function render(s) {
    $("#updated").textContent = "Mis à jour " + new Date(s.ts * 1000).toLocaleTimeString("fr-FR");
    const st = s.state, syn = $("#synoptic");
    syn.innerHTML = "";
    for (const stage of s.stages) {
      let cls = "on", txt = "en service";
      if (stage === "désinfection" && !st.disinfection_enabled) { cls = "off"; txt = "ARRÊTÉE"; }
      if (stage === "distribution" && !st.distribution_open) { cls = "off"; txt = "fermée"; }
      if (st.bypass[stage]) { cls = "bypassed"; txt = "BYPASS"; }
      syn.append(el("div", { class: `stage ${cls}` }, el("div", { class: "name" }, stage), el("div", { class: "st" }, txt)));
    }
    const m = s.measures, k = $("#kpis");
    k.innerHTML = "";
    const kpi = (label, v, unit) => el("div", { class: "kpi" }, el("div", { class: "v" }, v === null ? "—" : v.toFixed(2)), el("div", { class: "l" }, `${label} ${v === null ? "(capteur désactivé)" : unit}`));
    k.append(kpi("Chlore résiduel", m.chlore_residuel, "mg/L"), kpi("pH", m.ph, ""), kpi("Turbidité", m.turbidite, "NTU"), kpi("Débit", m.debit_m3h, "m³/h"));
    const al = $("#alarms");
    al.innerHTML = "";
    if (!s.alarms.length) al.append(el("li", { class: "muted" }, "Aucune alarme"));
    s.alarms.forEach(a => al.append(el("li", { class: a.level }, a.msg)));
    $("#setpoints").innerHTML = "";
    $("#setpoints").append(
      el("div", {}, "Dosage : ", Object.entries(st.dosing).map(([r, v]) => `${r} ${v} mg/L`).join(" · ")),
      el("div", {}, "Pompes : ", Object.entries(st.pumps).map(([p, v]) => `${p} ${v} %`).join(" · ")),
      el("div", {}, "Seuils : ", Object.entries(st.thresholds).map(([n, v]) => `${n} ${v}`).join(" · ")));
    if (s.last_command) {
      const c = s.last_command;
      $("#last").textContent = `${new Date(c.ts * 1000).toLocaleTimeString("fr-FR")} — ${c.actor} : ${c.action} ${JSON.stringify(c.params)}`;
    }
  }

  // ---- command catalogue ------------------------------------------------------
  function sel(name, options) { return el("select", { name }, options.map(o => el("option", { value: String(o.v) }, o.l))); }
  const bools = (t, f) => [{ v: "true", l: t }, { v: "false", l: f }];

  function form(action, opt) {
    switch (action) {
      case "pump.set_speed": return [sel("pump_id", opt.pumps.map(p => ({ v: p, l: p }))), el("input", { name: "speed", type: "number", min: 30, max: 90, value: 60, step: 1 })];
      case "alarm.set_threshold": return [sel("name", Object.keys(opt.thresholds).map(n => ({ v: n, l: n }))), el("input", { name: "value", type: "number", step: 0.1, value: 1 })];
      case "dosing.set_setpoint": return [sel("reagent", Object.entries(opt.reagents).map(([r, x]) => ({ v: r, l: `${r} (${x.min}–${x.max} ${x.unit})` }))), el("input", { name: "value", type: "number", step: 0.1, value: 1 })];
      case "disinfection.set": return [sel("enabled", bools("Activer", "ARRÊTER"))];
      case "bypass.set": return [sel("stage", opt.bypassable.map(s => ({ v: s, l: s }))), sel("enabled", bools("Activer bypass", "Désactiver bypass"))];
      case "distribution.set": return [sel("open", bools("Ouvrir", "Fermer"))];
      case "sensor.set_enabled": return [sel("sensor", opt.sensors.map(s => ({ v: s, l: s }))), sel("enabled", bools("Activer", "Désactiver"))];
      default: return [];
    }
  }

  function readParams(box) {
    const p = {};
    $$("select, input", box).forEach(i => {
      if (i.value === "true" || i.value === "false") p[i.name] = i.value === "true";
      else if (i.type === "number") p[i.name] = Number(i.value);
      else p[i.name] = i.value;
    });
    return p;
  }

  async function downloadHistory() {
    const res = await fetch("/api/scada/history.csv", { headers: { Authorization: `Bearer ${Session.token}` } });
    if (!res.ok) return toast("Export refusé", "err");
    const url = URL.createObjectURL(await res.blob());
    const a = el("a", { href: url, download: "historique.csv" }); document.body.append(a); a.click(); a.remove();
    URL.revokeObjectURL(url);
  }

  function renderCatalog() {
    const box = $("#commands");
    box.innerHTML = "";
    const order = { READ: 0, LOW: 1, HIGH: 2, CRITICAL: 3 };
    catalog.commands.sort((a, b) => order[a.level] - order[b.level]).forEach(c => {
      const fields = el("div", { class: "row" }, form(c.action, catalog.options));
      const btn = el("button", { class: c.level === "CRITICAL" ? "danger" : "primary", disabled: !c.allowed }, c.level === "READ" ? "Exécuter" : "Demander l'exécution");
      const card = el("div", { class: `cmd ${c.allowed ? "" : "locked"}` },
        el("div", { class: "row between" }, el("div", { class: "title" }, c.label), badge(c.level, `lvl-${c.level}`)),
        el("div", { class: "why" }, `${c.category} — ${c.why}. `, el("i", {}, c.requirements), c.allowed ? "" : " · non autorisé pour votre rôle"),
        fields, el("div", { class: "row" }, btn));
      btn.addEventListener("click", async () => {
        if (c.action === "history.export") return downloadHistory();
        if (c.action === "dashboard.read") return refresh();
        const res = await StepUp.run(c.action, readParams(fields), user);
        if (res) { toast(`Commande ${c.action} exécutée`, "ok"); refresh(); }
      });
      box.append(card);
    });
  }

  catalog = await api("/api/scada/catalog");
  renderCatalog();
  refresh();
  setInterval(refresh, 4000);
})();
