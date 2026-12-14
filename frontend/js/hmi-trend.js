"use strict";

const TELEMETRY_METRICS = {
  chlore_residuel: { label: "Chlore résiduel", unit: "mg/L", digits: 2, span: 0.10, color: "#64d9c8" },
  ph: { label: "pH", unit: "", digits: 2, span: 0.12, color: "#a8adff" },
  turbidite: { label: "Turbidité", unit: "NTU", digits: 2, span: 0.10, color: "#72afff" },
  debit_m3h: { label: "Débit", unit: "m³/h", digits: 1, span: 20, color: "#ebb478" },
};

function metricValue(value, metric) {
  return Number.isFinite(value) ? new Intl.NumberFormat("fr-FR", {
    minimumFractionDigits: metric.digits,
    maximumFractionDigits: metric.digits,
  }).format(value) : "—";
}

function makeTrend(canvas, picker, value, summary) {
  const history = [];
  const context = canvas.getContext("2d");
  const timeLabel = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });

  for (const [key, metric] of Object.entries(TELEMETRY_METRICS)) {
    picker.append(el("option", { value: key }, metric.label));
  }
  picker.value = "ph";

  function draw() {
    const key = picker.value;
    const metric = TELEMETRY_METRICS[key];
    const points = history.filter(sample => Number.isFinite(sample[key]));
    const last = history.at(-1);
    value.textContent = [metricValue(last?.[key], metric), metric.unit].filter(Boolean).join(" ");
    summary.textContent = history.length === 0 ? "En attente des relevés" :
      !points.length ? "Aucune mesure disponible" :
        `${points.length} ${points.length === 1 ? "relevé" : "relevés"} · ${metric.label}`;
    if (!context) return;

    const { width, height } = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const scale = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.setTransform(scale, 0, 0, scale, 0, 0);
    const left = width < 400 ? 47 : 58;
    const right = width - 12;
    const top = 18;
    const bottom = height - 27;
    const low = points.length ? Math.min(...points.map(p => p[key])) : 0;
    const high = points.length ? Math.max(...points.map(p => p[key])) : 0;
    const range = Math.max(high - low, metric.span);
    const yMax = high + (range - (high - low)) / 2 + range * 0.14;
    const yMin = low - (range - (high - low)) / 2 - range * 0.14;
    const firstTime = history[0]?.ts || 0;
    const timeSpan = Math.max((last?.ts || 0) - firstTime, 1);
    const xFor = ts => history.length > 1 ? left + (right - left) * (ts - firstTime) / timeSpan : (left + right) / 2;
    const yFor = n => top + (bottom - top) * (yMax - n) / (yMax - yMin);

    context.font = "10px Consolas, monospace";
    context.textBaseline = "middle";
    context.textAlign = "right";
    for (let i = 0; i < 5; i++) {
      const y = top + (bottom - top) * i / 4;
      context.strokeStyle = "#263743";
      context.beginPath();
      context.moveTo(left, y);
      context.lineTo(right, y);
      context.stroke();
      if (points.length) {
        context.fillStyle = "#a5b6c4";
        context.fillText(metricValue(yMax - (yMax - yMin) * i / 4, metric), left - 8, y);
      }
    }
    if (!points.length) {
      context.fillStyle = "#a5b6c4";
      context.textAlign = "center";
      context.fillText(summary.textContent, (left + right) / 2, (top + bottom) / 2);
      return;
    }

    context.lineWidth = 2;
    context.strokeStyle = metric.color;
    context.fillStyle = metric.color;
    context.beginPath();
    let connect = false;
    for (const sample of history) {
      if (!Number.isFinite(sample[key])) { connect = false; continue; }
      const x = xFor(sample.ts), y = yFor(sample[key]);
      if (connect) context.lineTo(x, y);
      else context.moveTo(x, y);
      connect = true;
    }
    context.stroke();
    const newest = points.at(-1);
    context.beginPath();
    context.arc(xFor(newest.ts), yFor(newest[key]), 3.5, 0, Math.PI * 2);
    context.fill();

    context.fillStyle = "#a5b6c4";
    context.textAlign = "center";
    if (timeSpan <= 1) {
      context.fillText(timeLabel.format(new Date(firstTime * 1000)), (left + right) / 2, bottom + 16);
    } else {
      context.textAlign = "left";
      context.fillText(timeLabel.format(new Date(firstTime * 1000)), left, bottom + 16);
      context.textAlign = "right";
      context.fillText(timeLabel.format(new Date(last.ts * 1000)), right, bottom + 16);
    }
  }

  picker.addEventListener("change", draw);
  new ResizeObserver(draw).observe(canvas);
  return {
    add(ts, measures) {
      if (history.at(-1)?.ts === ts) history.pop();
      history.push({ ...measures, ts });
      while (history.length && history[0].ts < ts - 120) history.shift();
      draw();
    },
  };
}
