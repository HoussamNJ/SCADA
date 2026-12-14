// Shared helpers: API client, session handling, navigation, DOM utilities.
"use strict";

const Session = {
  get token() { return sessionStorage.getItem("sb_token"); },
  get user() { try { return JSON.parse(sessionStorage.getItem("sb_user")); } catch { return null; } },
  set(token, user) { sessionStorage.setItem("sb_token", token); sessionStorage.setItem("sb_user", JSON.stringify(user)); },
  setUser(user) { sessionStorage.setItem("sb_user", JSON.stringify(user)); },
  clear() { sessionStorage.removeItem("sb_token"); sessionStorage.removeItem("sb_user"); },
};

class ApiError extends Error {
  constructor(status, body) {
    super((body && body.message) || `Erreur ${status}`);
    this.status = status; this.code = body && body.error; this.details = body && body.details;
  }
}

async function api(path, { method = "GET", body, headers = {} } = {}) {
  const h = { ...headers };
  if (Session.token) h["Authorization"] = `Bearer ${Session.token}`;
  if (body !== undefined) h["Content-Type"] = "application/json";
  const res = await fetch(path, { method, headers: h, body: body !== undefined ? JSON.stringify(body) : undefined });
  const isJson = (res.headers.get("content-type") || "").includes("application/json");
  const data = isJson ? await res.json() : await res.text();
  if (!res.ok) {
    if (res.status === 401 && ["session_invalid", "token_expired", "no_token", "account_disabled"].includes(data.error)) {
      Session.clear(); location.href = "/ui/index.html?expired=1";
    }
    throw new ApiError(res.status, data);
  }
  return data;
}

const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(e.dataset, v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}

function toast(msg, kind = "ok", ms = 4500) {
  let box = $("#toast");
  if (!box) { box = el("div", { id: "toast" }); document.body.append(box); }
  const a = el("div", { class: `alert ${kind}` }, msg);
  box.append(a);
  setTimeout(() => a.remove(), ms);
}

function fmtDate(s) { if (!s) return "—"; const d = new Date(s); return d.toLocaleString("fr-FR"); }
function badge(text, cls) { return el("span", { class: `badge ${cls}` }, text); }

const STATUS_FR = { active: "Actif", pending_enrolment: "Enrôlement en attente", suspended: "Suspendu", revoked: "Révoqué" };

const NAV = [
  { href: "hmi.html", label: "Supervision SCADA", perm: "scada:read" },
  { href: "admin.html", label: "Identités & enrôlement", perm: "users:manage" },
  { href: "audit.html", label: "Audit", perm: "audit:read" },
  { href: "privacy.html", label: "Mes données", perm: "self:read" },
];

function homeFor(user) {
  const p = user.permissions || [];
  if (p.includes("users:manage")) return "admin.html";
  if (p.includes("audit:read")) return "audit.html";
  return "hmi.html";
}

// Guard + header. Returns the user or redirects to login.
async function bootPage(requiredPerm) {
  if (!Session.token) { location.href = "/ui/index.html"; return null; }
  let user;
  try { user = await api("/api/auth/me"); Session.setUser(user); }
  catch { Session.clear(); location.href = "/ui/index.html"; return null; }
  if (requiredPerm && !user.permissions.includes(requiredPerm)) { location.href = homeFor(user); return null; }
  const page = location.pathname.split("/").pop();
  const header = el("header", { class: "top" },
    el("a", { class: "brand", href: homeFor(user), title: "SCADA-BioAuth" },
      el("img", { src: "img/logo-mark.svg", alt: "", width: "26", height: "26" }),
      el("span", {}, "SCADA", el("span", { class: "accent" }, "·BioAuth"))),
    el("nav", { "aria-label": "Navigation principale" }, NAV.filter(n => user.permissions.includes(n.perm)).map(n =>
      el("a", { href: n.href, class: page === n.href ? "active" : "", "aria-current": page === n.href ? "page" : null }, n.label))),
    el("div", { class: "who" }, el("div", {}, user.display_name), el("div", { class: "muted" }, user.role_label)),
    el("button", { class: "sm", onclick: async () => { try { await api("/api/auth/logout", { method: "POST" }); } catch {} Session.clear(); location.href = "/ui/index.html"; } }, "Déconnexion"));
  document.body.prepend(header);
  return user;
}

function showError(target, err) {
  target.classList.remove("hidden");
  target.className = "alert err";
  target.textContent = err.message || String(err);
}
