"use strict";
(function () {
  const msg = $("#msg");
  if (new URLSearchParams(location.search).get("expired")) { msg.className = "alert warn"; msg.textContent = "Session expirée, reconnectez-vous."; }
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    msg.className = "hidden";
    try {
      const out = await api("/api/auth/login", { method: "POST", body: {
        username: $("#username").value.trim(), password: $("#password").value, otp: $("#otp").value || null } });
      Session.set(out.access_token, out.user);
      location.href = out.user.must_change_password ? "privacy.html#security" : homeFor(out.user);
    } catch (err) {
      if (err.code === "otp_required") { $("#otp-row").classList.remove("hidden"); $("#otp").focus(); }
      showError(msg, err);
    }
  });
})();
