const errorBox = document.getElementById("setupError");

function showError(message) {
  errorBox.hidden = !message;
  errorBox.textContent = message || "";
}

async function post(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify(body || {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail;
    const message = typeof detail === "string" ? detail : (detail && detail.message) || "Setup failed.";
    throw new Error(message);
  }
  return data;
}

document.getElementById("unlockForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    await post("/api/setup/unlock", { token: document.getElementById("setupToken").value });
    document.getElementById("unlockForm").hidden = true;
    document.getElementById("adminForm").hidden = false;
    document.getElementById("advancedBtn").hidden = false;
    document.getElementById("setupLead").textContent = "Create the first admin.";
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("adminForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    await post("/api/setup/admin", {
      email: document.getElementById("adminEmail").value,
      password: document.getElementById("adminPassword").value,
    });
    document.getElementById("adminForm").hidden = true;
    document.getElementById("urlForm").hidden = false;
    document.getElementById("setupLead").textContent = "Confirm the public address.";
    const status = await fetch("/api/setup/status").then((r) => r.json());
    document.getElementById("publicUrl").value = status.public_base_url || "";
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("urlForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    await post("/api/setup/url", { public_base_url: document.getElementById("publicUrl").value });
    document.getElementById("urlForm").hidden = true;
    document.getElementById("finishBox").hidden = false;
    document.getElementById("setupLead").textContent = "Finish setup.";
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("finishBtn").addEventListener("click", async () => {
  showError("");
  try {
    const data = await post("/api/setup/finish", {});
    document.getElementById("finishBox").hidden = true;
    document.getElementById("doneBox").hidden = false;
    document.getElementById("shownToken").textContent = data.admin_token || "";
    document.getElementById("setupLead").textContent = "Setup is finished.";
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("advancedBtn").addEventListener("click", async () => {
  showError("");
  try {
    await post("/api/setup/mode", { mode: "advanced" });
    document.getElementById("setupLead").textContent = "Advanced setup is on. You can still finish with the same steps.";
  } catch (err) {
    showError(err.message);
  }
});
