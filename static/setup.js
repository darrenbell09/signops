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
    document.getElementById("connectBox").hidden = false;
    document.getElementById("setupLead").textContent = "Connect the directory, or skip and use a CSV.";
  } catch (err) {
    showError(err.message);
  }
});

function showM365Script(data) {
  const box = document.getElementById("m365Script");
  box.hidden = false;
  box.textContent = data.script || "";
  document.getElementById("m365SaveForm").hidden = false;
}

document.getElementById("m365PrepareBtn").addEventListener("click", async () => {
  showError("");
  try {
    showM365Script(await post("/api/connect/m365/prepare", {}));
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("m365RotateBtn").addEventListener("click", async () => {
  showError("");
  if (!window.confirm("Replace the Microsoft 365 private key now? The current key stops working immediately. Upload the new certificate before directory sync can run again.")) return;
  try {
    showM365Script(await post("/api/connect/m365/rotate", { confirm: true }));
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("m365SaveForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    await post("/api/connect/m365/save", {
      tenant_id: document.getElementById("m365Tenant").value,
      client_id: document.getElementById("m365Client").value,
    });
    await post("/api/connect/m365/validate", {});
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("googleCommandBtn").addEventListener("click", async () => {
  showError("");
  try {
    const params = new URLSearchParams({
      project_id: document.getElementById("googleProject").value.trim(),
      runtime_principal: document.getElementById("googleRuntime").value.trim(),
    });
    const res = await fetch("/api/connect/google/command?" + params.toString(), { credentials: "same-origin" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = data.detail;
      const message = typeof detail === "string" ? detail : (detail && detail.message) || "Setup failed.";
      throw new Error(message);
    }
    const box = document.getElementById("googleCommand");
    box.hidden = false;
    box.textContent = (data.command || "") + "\n\n" + (data.warning || "");
    document.getElementById("googleSaveForm").hidden = false;
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("googleSaveForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    await post("/api/connect/google/save", {
      service_account_email: document.getElementById("googleEmail").value,
      customer_id: document.getElementById("googleCustomer").value,
    });
    await post("/api/connect/google/validate", {});
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("connectDoneBtn").addEventListener("click", () => {
  document.getElementById("connectBox").hidden = true;
  document.getElementById("finishBox").hidden = false;
  document.getElementById("setupLead").textContent = "Finish setup.";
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
