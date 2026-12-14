"use strict";

function makeSynoptic(canvas) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return { update() {}, setOnline() {} };

  const width = 1280, height = 520;
  const colors = { raw: "#4ac9ed", process: "#a397ff", finished: "#6ce0bc", bypass: "#f1bb6c", stopped: "#fa908b" };
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const equipment = [
    { name: "Captage", x: 93, color: "raw" },
    { name: "Dégrillage", x: 241, color: "raw" },
    { name: "Coagulation", x: 444, color: "process", bypass: "coagulation" },
    { name: "Décantation", x: 634, color: "process", bypass: "décantation" },
    { name: "Filtration", x: 826, color: "process", bypass: "filtration" },
    { name: "Désinfection", x: 1003, color: "finished", switch: "disinfection_enabled" },
    { name: "Distribution", x: 1178, color: "finished", switch: "distribution_open" },
  ];
  let snapshot = null, online = false, inView = false, frame = 0, lastDraw = 0;
  let pixelWidth = width, pixelHeight = height;

  function paint(path, fill, stroke, weight = 1) {
    if (fill) { ctx.fillStyle = fill; ctx.fill(path); }
    if (stroke) { ctx.lineWidth = weight; ctx.strokeStyle = stroke; ctx.stroke(path); }
  }

  function rounded(x, y, w, h, radius, fill, stroke, weight) {
    const path = new Path2D();
    path.roundRect(x, y, w, h, radius);
    paint(path, fill, stroke, weight);
    return path;
  }

  function ellipse(x, y, rx, ry, fill, stroke, weight) {
    const path = new Path2D();
    path.ellipse(x, y, rx, ry, 0, 0, Math.PI * 2);
    paint(path, fill, stroke, weight);
  }

  function line(points, color, weight = 1, radius = 0) {
    const path = new Path2D();
    path.moveTo(...points[0]);
    for (let i = 1; i < points.length - 1; i++) {
      const [x, y] = points[i], [px, py] = points[i - 1], [nx, ny] = points[i + 1];
      const bend = Math.min(radius, Math.hypot(x - px, y - py) / 2, Math.hypot(nx - x, ny - y) / 2);
      path.arcTo(x, y, nx, ny, bend);
    }
    path.lineTo(...points.at(-1));
    paint(path, null, color, weight);
    return path;
  }

  function polygon(points, fill, stroke, weight) {
    const path = new Path2D();
    path.moveTo(...points[0]);
    for (const point of points.slice(1)) path.lineTo(...point);
    path.closePath();
    paint(path, fill, stroke, weight);
  }

  function gradient(x, y, dx, dy, stops) {
    const ramp = ctx.createLinearGradient(x, y, x + dx, y + dy);
    for (const [position, color] of stops) ramp.addColorStop(position, color);
    return ramp;
  }

  function steel(x, y, size) {
    return gradient(x, y, size, 0, [[0, "#243742"], [.13, "#547280"], [.3, "#7c99a4"], [.56, "#415a66"], [.82, "#68828d"], [1, "#273e49"]]);
  }

  function label(text, x, y, { color = "#e5f1f5", size = 13, weight = 600, align = "left", mono = false } = {}) {
    ctx.fillStyle = color;
    ctx.font = `${weight} ${size}px ${mono ? "Consolas, monospace" : "'Segoe UI', system-ui, sans-serif"}`;
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.fillText(text, x, y);
  }

  function pipe(points, tone, active, elapsed, selected = active) {
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    const path = line(points, "#070f16", 20, 12);
    paint(path, null, "#45616d", 16);
    paint(path, null, "#182c38", 12);
    if (selected) {
      paint(path, null, tone + "66", 8);
      paint(path, null, tone + "bd", 3);
    }
    if (active) {
      ctx.setLineDash([6, 18]);
      ctx.lineDashOffset = -elapsed * .025;
      paint(path, null, "#defffbea", 1.7);
      ctx.setLineDash([]);
      ctx.lineDashOffset = 0;
      let longest = 29;
      let arrow = null;
      for (let i = 1; i < points.length; i++) {
        const [x, y] = points[i - 1], [nx, ny] = points[i];
        const size = Math.hypot(nx - x, ny - y);
        if (size <= longest) continue;
        longest = size;
        arrow = { x: (x + nx) / 2, y: (y + ny) / 2, dx: (nx - x) / size, dy: (ny - y) / size };
      }
      if (arrow) {
        const { x, y, dx, dy } = arrow;
        line([[x - 4 * dx + 3 * dy, y - 4 * dy - 3 * dx], [x, y],
          [x - 4 * dx - 3 * dy, y - 4 * dy + 3 * dx]], "#effffe", 1.5);
      }
    }
  }

  function coupling(x, y) {
    rounded(x - 6, y - 12, 12, 24, 2, steel(x - 6, y, 12), "#17333e");
    line([[x, y - 9], [x, y + 9]], "#b7ced399");
  }

  function liquid(x, y, w, h, tone, elapsed, phase = 0) {
    const surface = new Path2D();
    surface.moveTo(x, y + 2);
    for (let offset = 0; offset <= w; offset += 3) {
      surface.lineTo(x + offset, y + Math.sin(offset / 10 + elapsed / 560 + phase) * 2.7);
    }
    surface.lineTo(x + w, y + h);
    surface.lineTo(x, y + h);
    surface.closePath();
    const fill = gradient(x, y, 0, h, [[0, tone + "e0"], [.3, tone + "8c"], [1, tone + "32"]]);
    paint(surface, fill, tone + "70");
    for (let i = 0; i < 10; i++) {
      const dx = 5 + (i * 22.7 + elapsed * .006) % (w - 10);
      const dy = 7 + (i * 13.3) % Math.max(1, h - 10);
      ellipse(x + dx, y + dy, i % 3 === 0 ? 1.7 : 1, 1, "#ebfffc65");
    }
  }

  function tank(x, y, w, h, tone, kind, active, elapsed) {
    const center = x + w / 2;
    const metal = steel(x, y, w);
    ellipse(center, y + h + 23, w * .59, 8, "#020e17a8");
    for (const support of [x + 15, x + w - 22]) {
      rounded(support, y + h - 10, 8, 32, 2, steel(support, y, 8), "#254451");
      rounded(support - 4, y + h + 19, 16, 4, 2, "#486673");
    }
    if (kind === "settle") {
      polygon([[x + 6, y + h - 25], [x + w - 6, y + h - 25], [center + 24, y + h + 12], [center - 24, y + h + 12]], metal, "#2e4650", 2);
      line([[center, y + h + 12], [center, y + h + 25]], "#60818e", 9);
    }
    rounded(x, y + 2, w, h - 4, 17, metal, "#92aeb7", 1.2);
    ellipse(center, y + 8, w / 2 - 1, 12, metal, "#afc1c7");
    ellipse(center, y + h - 9, w / 2 - 2, 11, "#344e5c", "#67848d");

    const inset = rounded(x + 9, y + 19, w - 18, h - 31, 10, "#0b1b25", "#9bb6bc9c");
    ctx.save();
    ctx.clip(inset);
    const surfaceY = y + (kind === "filter" ? h * .36 : h * .47);
    liquid(x + 7, surfaceY, w - 14, h - (surfaceY - y), tone, active ? elapsed : 0, x / 190);
    if (kind === "settle") {
      polygon([[x + 8, y + h - 29], [x + w - 9, y + h - 31], [x + w - 8, y + h], [x + 8, y + h]], "#85646b91");
      line([[x + 7, y + h - 28], [x + w - 8, y + h - 30]], "#e5a4809e", 2);
    } else if (kind === "filter") {
      for (const [index, band] of ["#b1a891", "#8e7866", "#504853"].entries()) {
        rounded(x + 7, y + h - 51 + index * 13, w - 14, 13, 0, band);
        for (let i = 0; i < 9; i++) ellipse(x + 13 + i * 12, y + h - 44 + index * 13, 1.6, 1.2, "#ddd6ba92");
      }
    } else if (kind === "treat") {
      rounded(x + 26, y + 31, w - 52, 10, 5, "#76dfc822", "#84ebcb99");
      for (let i = 0; i < 4; i++) line([[x + 32 + i * 12, y + 42], [x + 32 + i * 12, y + 55]], tone + "99", 1.5);
    }
    const shine = gradient(x, y, w, 0, [[0, "#ffffff16"], [.27, "#ffffff22"], [.44, "#ffffff05"], [1, "#00000032"]]);
    rounded(x + 9, y + 22, w - 18, h - 34, 0, shine);
    ctx.restore();
    line([[x + 12, y + 28], [x + 12, y + h - 25]], "#e1ffff60", 1);

    if (kind === "mix") {
      rounded(center - 20, y - 26, 40, 17, 4, steel(center - 20, y, 40), "#73909c");
      rounded(center - 11, y - 32, 22, 8, 3, "#3f606e", "#8daab4");
      ellipse(center + 12, y - 18, 2.5, 2.5, active ? colors.finished : "#647680");
      line([[center, y - 9], [center, y + h - 31]], "#cae2e4", 3);
      const pitch = active ? Math.cos(elapsed / 330) * 6 : 2;
      polygon([[center - 21, y + h - 36], [center, y + h - 30], [center + 21, y + h - 34 - pitch], [center + 20, y + h - 27 - pitch], [center, y + h - 29], [center - 21, y + h - 27]], "#c6dbe4", "#668795");
    }
  }

  function intake(tone, elapsed) {
    rounded(37, 191, 112, 94, 12, steel(37, 191, 112), "#748f9d");
    const mask = rounded(44, 200, 98, 74, 7, "#0c202b", "#6a93a2");
    ctx.save();
    ctx.clip(mask);
    liquid(40, 228, 106, 48, tone, elapsed, 1);
    ctx.restore();
    ellipse(145, 244, 7, 12, "#304f5d", "#a0bac3");
    line([[55, 205], [132, 205]], "#afc6cc88");
  }

  function screen(tone, elapsed) {
    rounded(185, 175, 109, 88, 10, steel(185, 175, 109), "#86a1aa");
    const mask = rounded(194, 183, 91, 73, 7, "#122631", "#86a0a8");
    ctx.save();
    ctx.clip(mask);
    liquid(190, 225, 99, 31, tone, elapsed);
    for (let i = 0; i < 7; i++) line([[200 + i * 11, 249], [212 + i * 11, 189]], "#b4ced6bc", 2.6);
    ctx.restore();
    rounded(221, 164, 37, 15, 4, "#3c5b66", "#9bb6bd");
  }

  function valve(open) {
    rounded(1122, 201, 41, 26, 7, steel(1122, 201, 41), "#7894a0");
    polygon([[1125, 205], [1142, 214], [1125, 223]], "#122b35", "#99b6bc");
    polygon([[1160, 205], [1142, 214], [1160, 223]], "#122b35", "#99b6bc");
    line([[1142, 209], [1142, 190]], "#9bb7c1", 4);
    ellipse(1142, 186, 15, 5, "#28414c", open ? colors.finished : colors.stopped, 2);
    polygon([[1218, 195], [1242, 195], [1242, 181], [1260, 214], [1242, 247], [1242, 233], [1218, 233]],
      open ? "#224b48" : "#293840", open ? colors.finished : "#60737d");
    line([[1226, 214], [1250, 214]], open ? colors.finished : "#61737c", 2);
  }

  function instrumentTray(x, y, w) {
    rounded(x, y, w, 106, 10, "#112630", "#3c5764");
    line([[x + 10, y + 2], [x + w - 10, y + 2]], "#9ec5cc22");
  }

  function pump(x, key, speed, elapsed) {
    const y = 382, cx = x + 39, cy = y + 58;
    const running = speed > 0;
    const tone = running ? colors.finished : "#93a9b2";
    instrumentTray(x, y, 156);
    label(key, x + 16, y + 19, { size: 13, mono: true });
    const start = Math.PI * .75, end = start + Math.PI * 1.5;
    ellipse(cx, cy, 23, 23, steel(cx - 24, cy, 48), "#819ca5");
    ellipse(cx, cy, 19, 19, "#13252e", "#283f4a");
    for (let i = 0; i < 5; i++) {
      const theta = Math.PI * 2 * i / 5 + (running ? elapsed / 360 : 0);
      line([[cx + Math.cos(theta) * 5, cy + Math.sin(theta) * 5],
        [cx + Math.cos(theta + .37) * 14, cy + Math.sin(theta + .37) * 14]], "#7897a0", 3);
    }
    ellipse(cx, cy, 4, 4, "#a0b9c0");
    const arc = new Path2D();
    arc.arc(cx, cy, 26, start, end);
    paint(arc, null, "#435c66", 2);
    if (running) {
      const progress = new Path2D();
      progress.arc(cx, cy, 26, start, start + (end - start) * Math.min(speed / 100, 1));
      paint(progress, null, tone, 2.5);
    }
    label(Number.isFinite(speed) ? `${metricValue(speed, { digits: 0 })} %` : "—", x + 77, y + 50,
      { size: 24, mono: true, weight: 700 });
    label(!Number.isFinite(speed) ? "En attente" : running ? "En marche" : "À l’arrêt", x + 78, y + 75, { color: tone, size: 12 });
  }

  function measure(x, key, value, description, out) {
    const y = 382, metric = TELEMETRY_METRICS[key];
    instrumentTray(x, y, 164);
    const tone = !Number.isFinite(value) ? "#8ea8b1" : out ? colors.stopped : metric.color;
    rounded(x + 12, y + 14, 3, 13, 1, tone);
    label(metric.label, x + 21, y + 20, { size: 13 });
    const reading = metricValue(value, metric);
    label(reading, x + 14, y + 53, { size: 24, weight: 700, mono: true });
    ctx.font = "700 24px Consolas, monospace";
    const valueWidth = ctx.measureText(reading).width;
    if (Number.isFinite(value) && metric.unit) label(metric.unit, x + 20 + valueWidth, y + 54, { color: "#adc4cf", size: 10 });
    label(Number.isFinite(value) ? description : snapshot ? "Capteur indisponible" : "En attente", x + 14, y + 83,
      { color: out ? colors.stopped : "#b5c9d2", size: 11 });
  }

  function zones() {
    const areas = [[28, 330, "PRISE D’EAU"], [351, 902, "TRAITEMENT"], [923, 1252, "DÉSINFECTION ET DISTRIBUTION"]];
    for (const [start, end, name] of areas) {
      line([[start, 35], [end, 35]], "#80a6b365");
      line([[start, 35], [start, 41]], "#80a6b380");
      label(name, start + 9, 22, { color: "#a3c0cb", size: 11, mono: true });
    }
    line([[28, 346], [1251, 346]], "#6b9cac55");
    label("POMPES", 28, 364, { color: "#b0c8d1", size: 11, mono: true });
    label("INSTRUMENTATION", 548, 364, { color: "#b0c8d1", size: 11, mono: true });
  }

  function draw(elapsed = 0) {
    ctx.setTransform(pixelWidth / width, 0, 0, pixelHeight / height, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const state = snapshot?.state;
    const measured = snapshot?.measures;
    const flow = online && measured?.debit_m3h > 0;
    const moving = flow ? elapsed : 0;
    const bypass = state?.bypass || {};
    const routes = [
      [[[125, 244], [161, 244], [161, 205], [198, 205]], colors.raw],
      [[[285, 217], [327, 217], [327, 254], [388, 254]], colors.raw],
      [[[497, 251], [536, 251], [536, 218], [576, 218]], colors.process],
      [[[692, 225], [730, 225], [730, 254], [774, 254]], colors.process],
      [[[880, 227], [916, 227], [916, 248], [957, 248]], colors.process],
      [[[1047, 220], [1077, 220], [1077, 214], [1219, 214]], colors.finished],
    ];
    zones();
    pipe([[441, 325], [92, 325], [92, 278]], colors.raw, flow, moving);
    for (const [index, key] of ["P1", "P2", "P3"].entries()) {
      const x = 105 + index * 168;
      pipe([[x, 388], [x, 325]], colors.raw, flow && state?.pumps[key] > 0, moving);
      ellipse(x, 325, 5, 5, "#355563", "#7a9ba4");
    }
    for (const [points, color] of routes) pipe(points, color, flow, moving);
    for (const [name, a, b, y, inputY, outputY] of [
      ["coagulation", 356, 535, 143, 254, 251],
      ["décantation", 548, 727, 142, 218, 225],
      ["filtration", 748, 907, 143, 254, 227],
    ]) {
      if (bypass[name]) pipe([[a, inputY], [a, y], [b, y], [b, outputY]], colors.bypass, flow, moving, online);
    }
    for (const [x, y] of [[172, 205], [348, 254], [548, 218], [748, 254], [935, 248], [1093, 214], [1194, 214]]) coupling(x, y);
    intake(colors.raw, moving);
    screen(colors.raw, moving);
    tank(382, 178, 124, 121, colors.process, "mix", flow && !bypass.coagulation, moving);
    tank(568, 168, 132, 113, colors.process, "settle", flow && !bypass.décantation, moving);
    tank(766, 181, 120, 117, colors.process, "filter", flow && !bypass.filtration, moving);
    tank(948, 174, 109, 116, state?.disinfection_enabled ? colors.finished : "#7897a0", "treat", flow, moving);
    valve(state?.distribution_open);

    for (const stage of equipment) {
      const skipped = bypass[stage.bypass];
      const stopped = stage.switch && state?.[stage.switch] === false;
      const status = !state ? "En attente" : skipped ? "Bypass actif" : stopped
        ? (stage.switch === "distribution_open" ? "Fermée" : "À l’arrêt") : "En service";
      const tone = !online ? "#97aeb7" : skipped ? colors.bypass : stopped ? colors.stopped : colors[stage.color];
      label(stage.name, stage.x, 84, { size: 16, align: "center" });
      ellipse(stage.x - 41, 105, 3, 3, tone);
      label(status, stage.x - 32, 105, { size: 11, color: tone });
    }
    for (const [index, key] of ["P1", "P2", "P3"].entries()) pump(28 + index * 168, key, state?.pumps[key], moving);

    const limits = state?.thresholds;
    const ph = measured?.ph, turbidity = measured?.turbidite, chlorine = measured?.chlore_residuel;
    measure(548, "ph", ph, limits ? `Plage ${metricValue(limits.ph_min, { digits: 1 })} à ${metricValue(limits.ph_max, { digits: 1 })}` : "",
      Number.isFinite(ph) && (ph < limits.ph_min || ph > limits.ph_max));
    measure(727, "turbidite", turbidity, limits ? `Seuil max. ${metricValue(limits.turbidite_max, { digits: 2 })} NTU` : "",
      Number.isFinite(turbidity) && turbidity > limits.turbidite_max);
    measure(906, "chlore_residuel", chlorine, limits ? `Seuil min. ${metricValue(limits.chlore_min, { digits: 2 })} mg/L` : "",
      Number.isFinite(chlorine) && chlorine < limits.chlore_min);
    measure(1085, "debit_m3h", measured?.debit_m3h, state?.distribution_open ? "Distribution ouverte" : "Distribution fermée", false);
  }

  function shouldAnimate() {
    return online && inView && !document.hidden && !motion.matches && snapshot?.measures.debit_m3h > 0;
  }

  function tick(time) {
    frame = 0;
    if (!shouldAnimate()) return;
    if (time - lastDraw >= 50) { draw(time); lastDraw = time; }
    frame = requestAnimationFrame(tick);
  }

  function updateDisplay() {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    const elapsed = shouldAnimate() ? performance.now() : 0;
    draw(elapsed);
    if (elapsed) frame = requestAnimationFrame(tick);
  }

  new ResizeObserver(([entry]) => {
    const { width: cssWidth, height: cssHeight } = entry.contentRect;
    if (!cssWidth || !cssHeight) return;
    const scale = Math.min(devicePixelRatio || 1, 2);
    pixelWidth = canvas.width = Math.round(cssWidth * scale);
    pixelHeight = canvas.height = Math.round(cssHeight * scale);
    updateDisplay();
  }).observe(canvas);
  new IntersectionObserver(([entry]) => { inView = entry.isIntersecting; updateDisplay(); }).observe(canvas);
  motion.addEventListener("change", updateDisplay);
  document.addEventListener("visibilitychange", updateDisplay);
  return {
    update(data) { snapshot = data; updateDisplay(); },
    setOnline(value) { online = value; updateDisplay(); },
  };
}
