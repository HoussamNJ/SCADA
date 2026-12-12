// Workstation authenticator: non-extractable ECDSA P-256 key kept in IndexedDB (WebCrypto).
// The private key can sign but can never be exported, so stolen credentials used from
// another machine (Oldsmar-style remote access) cannot produce a valid signature.
"use strict";

const Workstation = {
  DB: "scada-bioauth", STORE: "keys", KEY: "workstation",
  _db() {
    return new Promise((res, rej) => {
      const r = indexedDB.open(this.DB, 1);
      r.onupgradeneeded = () => r.result.createObjectStore(this.STORE);
      r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
    });
  },
  async _get() {
    const db = await this._db();
    return new Promise((res, rej) => { const t = db.transaction(this.STORE).objectStore(this.STORE).get(this.KEY); t.onsuccess = () => res(t.result || null); t.onerror = () => rej(t.error); });
  },
  async _put(v) {
    const db = await this._db();
    return new Promise((res, rej) => { const t = db.transaction(this.STORE, "readwrite").objectStore(this.STORE).put(v, this.KEY); t.onsuccess = () => res(); t.onerror = () => rej(t.error); });
  },
  async info() { const r = await this._get(); return r ? { id: r.id, name: r.name, fingerprint: r.fingerprint } : null; },
  async createKey() {
    if (!window.crypto || !crypto.subtle) throw new Error("WebCrypto indisponible (https ou localhost requis).");
    const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign", "verify"]);
    const spki = new Uint8Array(await crypto.subtle.exportKey("spki", pair.publicKey));
    return { pair, spkiB64: btoa(String.fromCharCode(...spki)) };
  },
  async save(id, name, fingerprint, pair) { await this._put({ id, name, fingerprint, privateKey: pair.privateKey, publicKey: pair.publicKey }); },
  async forget() { await this._put(null); },
  async sign(message) {
    const r = await this._get();
    if (!r) throw new Error("Ce navigateur n'est pas un poste de contrôle enregistré.");
    const sig = new Uint8Array(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, r.privateKey, new TextEncoder().encode(message)));
    return { id: r.id, signature: btoa(String.fromCharCode(...sig)) };
  },
};

async function sha256Hex(data) {
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data;
  const h = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(h).map(b => b.toString(16).padStart(2, "0")).join("");
}

// Must match app/biometrics/samples.py::digest_samples
async function samplesDigest(frames) {
  const parts = [];
  for (const f of frames) parts.push(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(f))));
  const total = parts.reduce((a, p) => a + p.length, 0), all = new Uint8Array(total); let o = 0;
  for (const p of parts) { all.set(p, o); o += p.length; }
  return sha256Hex(all);
}
