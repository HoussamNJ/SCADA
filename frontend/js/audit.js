"use strict";
(async function () {
  const me = await bootPage("audit:read");
  if (!me) return;
  let last = [];
  async function load() {
    const q = new URLSearchParams({ limit: 300 });
    if ($("#f-cat").value) q.set("category", $("#f-cat").value);
    if ($("#f-out").value) q.set("outcome", $("#f-out").value);
    last = await api(`/api/audit/events?${q}`);
    const tb = $("#events"); tb.innerHTML = "";
    for (const e of last) {
      const d = { ...e.details };
      const summary = Object.entries(d).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ");
      tb.append(el("tr", {}, el("td", {}, e.seq), el("td", { class: "small mono" }, e.ts.replace("T", " ").slice(0, 19)),
        el("td", {}, e.category), el("td", { class: "mono small" }, e.event), el("td", { class: `out-${e.outcome}` }, e.outcome),
        el("td", {}, e.actor || (e.actor_id ?? "—")), el("td", {}, e.target || (e.target_id ?? "")),
        el("td", { class: "small" }, summary.length > 260 ? summary.slice(0, 260) + "…" : summary), el("td", { class: "mono small muted" }, e.hash)));
    }
    const s = await api("/api/audit/stats");
    $("#stats").innerHTML = "";
    $("#stats").append(el("table", {}, el("tbody", {}, Object.entries(s).sort().map(([k, v]) => el("tr", {}, el("td", {}, k), el("td", {}, v))))));
  }
  $("#verify").addEventListener("click", async () => {
    const r = await api("/api/audit/verify");
    const out = $("#verify-out"); out.innerHTML = "";
    out.append(r.valid ? el("span", { class: "badge st-active" }, `Chaîne intègre — ${r.events} évènements (#${r.first_seq} → #${r.last_seq})`)
      : el("span", { class: "badge st-revoked" }, `CHAÎNE ROMPUE à l'évènement #${r.broken_at}`));
    load();
  });
  $("#refresh").addEventListener("click", load);
  $("#export").addEventListener("click", () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(last, null, 2)], { type: "application/json" }));
    const a = el("a", { href: url, download: "audit.json" }); document.body.append(a); a.click(); a.remove();
  });
  load();
})();
