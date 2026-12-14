"use strict";
(async function () {
  const user = await bootPage("scada:read");
  if (!user) return;

  const thresholdNames = { ph_min: "pH min.", ph_max: "pH max.", turbidite_max: "Turbidité max.", chlore_min: "Chlore min." };
  const timeLabel = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const formatNumber = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 });
  const trend = makeTrend($("#trend-chart"), $("#trend-metric"), $("#trend-value"), $("#trend-summary"));
  const synoptic = makeSynoptic($("#process-canvas"));
  const refreshButton = $("#refresh-state");
  const measures = $("#kpis");
  let snapshot = null;
  let catalog = null;
  let pendingRefresh = null;
  let commandGroup = "adjust";

  const workstation = await Workstation.info().catch(() => null);
  const workstationStatus = $("#ws-status");
  workstationStatus.classList.add(workstation ? "is-ok" : "is-warn");
  workstationStatus.textContent = workstation ? `Poste · ${workstation.name}` : "Poste non enregistré";
  if (workstation) workstationStatus.title = `Clé du poste ${workstation.fingerprint}`;
  if (user.biometric_role && user.status !== "active") {
    showError($("#command-access"), new Error("Terminez l’enrôlement biométrique pour demander une commande."));
  }

  function formatTime(ts) {
    return timeLabel.format(new Date(ts * 1000));
  }

  function setTelemetry(online, detail) {
    const status = $("#telemetry-connection");
    status.className = `status-chip ${online ? "is-ok" : "is-error"}`;
    const text = online ? "Télémétrie en direct" : "Télémétrie indisponible";
    if (status.textContent !== text) status.textContent = text;
    const updated = $("#updated");
    updated.textContent = detail;
    $(".control-room").classList.toggle("telemetry-stale", !online);
    synoptic.setOnline(online);
  }

  function renderMeasures(data) {
    const thresholds = data.state.thresholds;
    const outside = {
      chlore_residuel: data.measures.chlore_residuel < thresholds.chlore_min,
      ph: data.measures.ph < thresholds.ph_min || data.measures.ph > thresholds.ph_max,
      turbidite: data.measures.turbidite > thresholds.turbidite_max,
    };
    measures.replaceChildren(...Object.entries(TELEMETRY_METRICS).map(([key, metric]) => {
      const reading = data.measures[key];
      const available = Number.isFinite(reading);
      const status = !available ? "Capteur désactivé" : outside[key] ? "Hors seuil" : key === "debit_m3h"
        ? (data.state.distribution_open ? "Distribution ouverte" : "Distribution fermée") : "Dans la plage";
      const tone = !available || outside[key] ? "is-warn" : "is-ok";
      return el("article", { class: `kpi metric-${key}` },
        el("div", { class: "metric-label" }, metric.label, el("span", { class: "metric-mark", "aria-hidden": "true" })),
        el("div", { class: "metric-reading" }, metricValue(reading, metric), available && metric.unit ? el("span", {}, metric.unit) : null),
        el("div", { class: `metric-status ${tone}` }, status));
    }));
  }

  function renderProcess(data) {
    const state = data.state;
    $("#synoptic").replaceChildren(...data.stages.map(stage => {
      const bypass = state.bypass[stage];
      const off = stage === "désinfection" && !state.disinfection_enabled ||
        stage === "distribution" && !state.distribution_open;
      const status = bypass ? "Bypass actif" : off ? (stage === "distribution" ? "Fermée" : "Arrêtée") : "En service";
      return el("li", {}, `${stage} — ${status}`);
    }));
    for (const button of $$(".process-pump")) {
      const speed = state.pumps[button.dataset.pump];
      button.setAttribute("aria-label", `Réglage de la pompe ${button.dataset.pump}, consigne ${formatNumber.format(speed)} %`);
    }
    synoptic.update(data);
    const pumps = Object.values(state.pumps).filter(speed => speed > 0).length;
    const bypasses = Object.values(state.bypass).filter(Boolean).length;
    const summary = [
      ["Pompes actives", `${pumps} / ${Object.keys(state.pumps).length}`],
      ["Distribution", state.distribution_open ? "Ouverte" : "Fermée"],
      ["Bypass actifs", String(bypasses)],
    ];
    $("#process-summary").replaceChildren(...summary.map(([label, value]) =>
      el("div", {}, el("dt", {}, label), el("dd", {}, value))));
  }

  function renderDetails(data) {
    const critical = data.alarms.some(alarm => alarm.level === "critical");
    const count = $("#alarm-count");
    count.className = `status-chip ${critical ? "is-error" : data.alarms.length ? "is-warn" : "is-ok"}`;
    count.textContent = String(data.alarms.length);
    const items = data.alarms.map(alarm => el("li", { class: `alarm-row ${alarm.level}` },
      el("span", { class: "alarm-level" }, alarm.level === "critical" ? "Critique" : "Haute"),
      el("span", {}, alarm.msg)));
    if (!items.length) items.push(el("li", { class: "alarm-empty" },
      el("span", { class: "all-clear-mark", "aria-hidden": "true" }), "Aucune alarme active"));
    $("#alarms").replaceChildren(...items);

    const groups = [
      ["Pompes", data.state.pumps, "%"],
      ["Dosage", data.state.dosing, "mg/L"],
      ["Seuils d’alarme", data.state.thresholds],
    ];
    $("#setpoints").replaceChildren(...groups.map(([label, values, unit]) =>
      el("div", { class: "setpoint-group" },
        el("h3", {}, label),
        el("dl", {}, Object.entries(values).map(([key, reading]) => el("div", {},
          el("dt", {}, thresholdNames[key] || key),
          el("dd", {}, formatNumber.format(reading), unit ? ` ${unit}` : "")))))));

    const last = $("#last");
    const command = data.last_command;
    if (!command) {
      last.textContent = "Aucune commande exécutée";
      return;
    }
    const label = catalog?.commands.find(item => item.action === command.action)?.label || command.action;
    last.replaceChildren(el("strong", {}, label),
      el("div", { class: "activity-meta" }, el("span", {}, command.actor), el("time", { datetime: new Date(command.ts * 1000).toISOString() }, formatTime(command.ts))),
      el("pre", { class: "json" }, JSON.stringify(command.params, null, 2)));
  }

  function refresh() {
    if (pendingRefresh) return pendingRefresh;
    pendingRefresh = (async () => {
      try {
        snapshot = await api("/api/scada/state");
        renderMeasures(snapshot);
        renderProcess(snapshot);
        renderDetails(snapshot);
        trend.add(snapshot.ts, snapshot.measures);
        setTelemetry(true, `Mis à jour à ${formatTime(snapshot.ts)}`);
        return true;
      } catch (error) {
        const detail = snapshot ? `Dernier relevé à ${formatTime(snapshot.ts)}` : error.message;
        setTelemetry(false, detail);
        return false;
      } finally {
        pendingRefresh = null;
      }
    })();
    return pendingRefresh;
  }

  async function refreshManually() {
    refreshButton.disabled = true;
    const ok = await refresh();
    refreshButton.disabled = false;
    toast(ok ? "Tableau de bord actualisé." : "Impossible d’actualiser la station.", ok ? "ok" : "err");
  }
  refreshButton.addEventListener("click", refreshManually);

  function field(label, control) {
    return el("label", { class: "command-field" }, el("span", {}, label), control);
  }

  function select(name, choices) {
    return el("select", { name }, choices.map(([value, label]) => el("option", { value }, label)));
  }

  function number(name) {
    return el("input", { name, type: "number", step: "any", required: true });
  }

  function numericFields(selectControl, valueControl, bounds, currentValue) {
    const update = () => {
      const { min, max } = bounds(selectControl.value);
      const current = currentValue(selectControl.value);
      valueControl.min = min;
      valueControl.max = max;
      valueControl.value = Number.isFinite(current) ? Math.min(max, Math.max(min, current)) : min;
    };
    selectControl.addEventListener("change", update);
    update();
  }

  function commandFields(action, options) {
    const names = values => values.map(value => [value, value]);
    const toggle = (name, yes, no) => select(name, [["true", yes], ["false", no]]);

    switch (action) {
      case "pump.set_speed": {
        const pump = select("pump_id", names(options.pumps));
        const speed = number("speed");
        numericFields(pump, speed, () => ({ min: 30, max: 90 }), id => snapshot?.state.pumps[id] || 60);
        return [field("Pompe", pump), field("Vitesse (%)", speed)];
      }
      case "alarm.set_threshold": {
        const threshold = select("name", Object.keys(options.thresholds).map(key => [key, thresholdNames[key] || key]));
        const value = number("value");
        numericFields(threshold, value, key => options.thresholds[key], key => snapshot?.state.thresholds[key]);
        return [field("Seuil", threshold), field("Valeur", value)];
      }
      case "dosing.set_setpoint": {
        const reagent = select("reagent", names(Object.keys(options.reagents)));
        const value = number("value");
        numericFields(reagent, value, key => options.reagents[key], key => snapshot?.state.dosing[key]);
        return [field("Réactif", reagent), field("Consigne (mg/L)", value)];
      }
      case "disinfection.set":
        return [field("État", toggle("enabled", "Activer", "Arrêter"))];
      case "bypass.set":
        return [field("Étape", select("stage", names(options.bypassable))), field("État", toggle("enabled", "Activer le bypass", "Quitter le bypass"))];
      case "distribution.set":
        return [field("État", toggle("open", "Ouvrir", "Fermer"))];
      case "sensor.set_enabled":
        return [field("Capteur", select("sensor", names(options.sensors))), field("État", toggle("enabled", "Activer", "Désactiver"))];
      default:
        return [];
    }
  }

  function commandParams(form) {
    const params = {};
    for (const [name, value] of new FormData(form)) {
      const input = form.elements.namedItem(name);
      params[name] = input.type === "number" ? Number(value) : value === "true" ? true : value === "false" ? false : value;
    }
    return params;
  }

  async function downloadHistory() {
    const response = await fetch("/api/scada/history.csv", { headers: { Authorization: `Bearer ${Session.token}` } });
    if (!response.ok) throw new Error("L’export de l’historique a échoué.");
    const url = URL.createObjectURL(await response.blob());
    const link = el("a", { href: url, download: "historique.csv" });
    document.body.append(link);
    link.click();
    setTimeout(() => { link.remove(); URL.revokeObjectURL(url); }, 1000);
  }

  function showCommandGroup(group) {
    commandGroup = group;
    for (const button of $$("#command-filters button")) {
      button.setAttribute("aria-pressed", String(group === button.dataset.group));
    }
    for (const card of $$("#commands [data-group]")) card.hidden = card.dataset.group !== group;
  }

  function renderCatalog() {
    const groupOf = { READ: "read", LOW: "adjust", HIGH: "adjust", CRITICAL: "critical" };
    const cards = catalog.commands.map(command => {
      const group = groupOf[command.level];
      const isExport = command.action === "history.export";
      const isRefresh = command.action === "dashboard.read";
      const action = el("button", {
        class: group === "critical" ? "danger" : group === "read" ? "secondary" : "primary",
        type: "submit", disabled: !command.allowed,
      }, isExport ? "Exporter le CSV" : isRefresh ? "Actualiser les mesures" : "Demander l’exécution");

      // Submit is handled through the signed challenge flow.
      const form = el("form", { class: "command-form" });
      const fields = commandFields(command.action, catalog.options);
      if (fields.length) form.append(el("fieldset", { class: "command-fields", disabled: !command.allowed }, fields));
      form.append(action);
      form.addEventListener("submit", async event => {
        event.preventDefault();
        if (!command.allowed) return;
        action.disabled = true;
        try {
          if (isRefresh) await refreshManually();
          else if (isExport) await downloadHistory();
          else if (await StepUp.run(command.action, commandParams(form), user)) {
            toast("Commande exécutée.");
            await refresh();
          }
        } catch (error) { toast(error.message, "err"); }
        finally { action.disabled = false; }
      });

      return el("article", { class: `cmd ${command.allowed ? "" : "locked"}`, dataset: { group, action: command.action } },
        el("div", { class: "command-heading" }, el("h3", {}, command.label), badge(command.level, `lvl-${command.level}`)),
        el("p", { class: "command-impact" }, command.why),
        el("p", { class: "command-requirements" }, command.allowed ? command.requirements : "Non autorisée pour votre rôle"),
        form);
    });
    $("#commands").replaceChildren(...cards);
    showCommandGroup(commandGroup);
  }

  $("#command-filters").addEventListener("click", ({ target }) => {
    const button = target.closest("button[data-group]");
    if (button) showCommandGroup(button.dataset.group);
  });
  for (const button of $$(".process-pump")) {
    button.addEventListener("click", () => {
      const card = $("#commands [data-action='pump.set_speed']");
      if (!card) return toast("Les commandes sont en cours de chargement.", "warn");
      showCommandGroup("adjust");
      const pump = $("select[name='pump_id']", card);
      if (pump.matches(":disabled")) {
        $("#command-filters [data-group='adjust']").focus();
        return;
      }
      pump.value = button.dataset.pump;
      pump.dispatchEvent(new Event("change"));
      pump.focus();
    });
  }
  const firstRefresh = refresh();
  try {
    catalog = await api("/api/scada/catalog");
    await firstRefresh;
    renderCatalog();
    if (snapshot) renderDetails(snapshot);
  } catch (error) { showError($("#commands"), error); }
  setInterval(refresh, 4000);
})();
