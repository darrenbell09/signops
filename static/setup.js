const errorBox = document.getElementById("setupError");

function showError(message) {
  errorBox.hidden = !message;
  errorBox.textContent = message || "";
}

function showOk(message) {
  // Reuse the error box styling only for failures; success goes in the lead line.
  showError("");
  if (message) document.getElementById("setupLead").textContent = message;
}

function hideAllSteps() {
  for (const id of ["unlockForm", "adminForm", "urlForm", "connectBox", "finishBox", "doneBox"]) {
    document.getElementById(id).hidden = true;
  }
}

function showStep(id) {
  hideAllSteps();
  document.getElementById(id).hidden = false;
  document.getElementById("advancedBtn").hidden = id === "unlockForm" || id === "doneBox";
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

function resumeFromStatus(status) {
  if (!status || !status.session_ok) {
    showStep("unlockForm");
    document.getElementById("setupLead").textContent = "Enter the setup code from your deploy output.";
    return;
  }
  const step = status.step || "pending";
  if (step === "unlocked") {
    showStep("adminForm");
    document.getElementById("setupLead").textContent = "Create the first admin.";
  } else if (step === "admin_created") {
    showStep("urlForm");
    document.getElementById("setupLead").textContent = "Confirm the public address.";
    document.getElementById("publicUrl").value = status.public_base_url || "";
  } else if (step === "url_confirmed") {
    showStep("connectBox");
    document.getElementById("setupLead").textContent = "Connect the directory, or skip and use a CSV.";
  } else {
    showStep("unlockForm");
  }
}

document.getElementById("unlockForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    await post("/api/setup/unlock", { token: document.getElementById("setupToken").value });
    showStep("adminForm");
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
    showStep("urlForm");
    document.getElementById("setupLead").textContent = "Confirm the public address.";
    const status = await fetch("/api/setup/status", { credentials: "same-origin" }).then((r) => r.json());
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
    showStep("connectBox");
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
    showOk("Script ready. Run it on your computer, then enter the Tenant ID and Client ID.");
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("m365RotateBtn").addEventListener("click", async () => {
  showError("");
  if (!window.confirm("Replace the Microsoft 365 private key now? The current key stops working immediately. Upload the new certificate before directory sync can run again.")) return;
  try {
    showM365Script(await post("/api/connect/m365/rotate", { confirm: true }));
    showOk("New certificate ready. Re-run the script, then save the IDs again.");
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
    const result = await post("/api/connect/m365/validate", {});
    showOk(result.message || "Microsoft 365 connected. Continue when you are ready.");
    document.getElementById("connectDoneBtn").focus();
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
    showOk("Command ready. Run it in Cloud Shell, then save the email and Customer ID.");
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
    const result = await post("/api/connect/google/validate", {});
    showOk(result.message || "Google Workspace connected. Continue when you are ready.");
    document.getElementById("connectDoneBtn").focus();
  } catch (err) {
    showError(err.message);
  }
});

document.getElementById("connectDoneBtn").addEventListener("click", () => {
  showStep("finishBox");
  document.getElementById("setupLead").textContent = "Finish setup.";
});

document.getElementById("finishBtn").addEventListener("click", async () => {
  showError("");
  try {
    const data = await post("/api/setup/finish", {});
    showStep("doneBox");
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

// Resume the wizard after a reload when the setup session cookie is still valid.
fetch("/api/setup/status", { credentials: "same-origin" })
  .then((res) => (res.ok ? res.json() : null))
  .then((status) => {
    if (status) resumeFromStatus(status);
  })
  .catch(() => {});
