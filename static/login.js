const errorBox = document.getElementById("loginError");

document.getElementById("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  errorBox.hidden = true;
  const res = await fetch("/api/local-login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({
      email: document.getElementById("loginEmail").value,
      password: document.getElementById("loginPassword").value,
    }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail;
    errorBox.textContent = typeof detail === "string" ? detail : (detail && detail.message) || "Sign-in failed.";
    errorBox.hidden = false;
    return;
  }
  window.location.assign("/");
});
