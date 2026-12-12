// Acquisition front-end: camera frames (JPEG). No microphone: face-only system.
// Raw samples stay in browser memory, are sent once over TLS and are never stored server-side.
"use strict";

const Media = {
  stream: null,
  async startCamera(video) {
    if (!navigator.mediaDevices) throw new Error("Caméra indisponible (contexte non sécurisé ? utilisez https ou localhost).");
    this.stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" }, audio: false });
    video.srcObject = this.stream;
    await video.play();
    return this.stream;
  },
  stopCamera() { if (this.stream) { this.stream.getTracks().forEach(t => t.stop()); this.stream = null; } },
  // Raw (non-mirrored) frame -> JPEG data URL
  grab(video, quality = 0.9) {
    const c = document.createElement("canvas");
    c.width = video.videoWidth || 640; c.height = video.videoHeight || 480;
    c.getContext("2d").drawImage(video, 0, 0, c.width, c.height);
    return c.toDataURL("image/jpeg", quality);
  },
  async burst(video, count, intervalMs, onFrame) {
    const frames = [];
    for (let i = 0; i < count; i++) {
      frames.push(this.grab(video));
      if (onFrame) onFrame(i, frames[i]);
      if (i < count - 1) await new Promise(r => setTimeout(r, intervalMs));
    }
    return frames;
  },
};
