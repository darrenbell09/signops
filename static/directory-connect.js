// Guided directory connect for /directory#connect. Uses /api/connect/* only.
// Never renders secrets; script and public certificate PEM are shown as textContent.

import { el } from "./common.js";

export function connectHref() {
  return "/directory#connect";
}

function clear(node) {
  node.replaceChildren();
}

function para(text, className = "meta") {
  return el("p", text, className);
}

function showBox(pre, text) {
  pre.hidden = !text;
  pre.textContent = text || "";
}

export function renderConnectPanel(root, {
  api,
  setStatus,
  onConnected,
}) {
  clear(root);
  const issues = el("div", "", "card-list");
  issues.id = "connectIssues";
  const m365Script = el("pre", "", "code-block");
  m365Script.id = "connectM365Script";
  m365Script.hidden = true;
  const googleCommand = el("pre", "", "code-block");
  googleCommand.id = "connectGoogleCommand";
  googleCommand.hidden = true;

  const m365Form = el("form", "", "inline-form", { id: "connectM365SaveForm", autocomplete: "off" });
  m365Form.hidden = true;
  const tenant = el("input", "", "", { id: "connectM365Tenant", name: "tenant_id", required: true, spellcheck: "false" });
  const client = el("input", "", "", { id: "connectM365Client", name: "client_id", required: true, spellcheck: "false" });
  const tenantLabel = el("label", "Tenant ID");
  tenantLabel.append(tenant);
  const clientLabel = el("label", "Client ID");
  clientLabel.append(client);
  m365Form.append(tenantLabel, clientLabel, el("button", "Save and validate Microsoft 365", "btn primary", { type: "submit" }));

  const googleForm = el("form", "", "inline-form", { id: "connectGoogleSaveForm", autocomplete: "off" });
  googleForm.hidden = true;
  const email = el("input", "", "", { id: "connectGoogleEmail", name: "service_account_email", required: true, spellcheck: "false" });
  const customer = el("input", "", "", { id: "connectGoogleCustomer", name: "customer_id", required: true, spellcheck: "false", placeholder: "C…" });
  const emailLabel = el("label", "Service account email");
  emailLabel.append(email);
  const customerLabel = el("label", "Customer ID");
  customerLabel.append(customer);
  googleForm.append(emailLabel, customerLabel, el("button", "Save and validate Google", "btn primary", { type: "submit" }));

  const googleProject = el("input", "", "", { id: "connectGoogleProject", spellcheck: "false" });
  const googleRuntime = el("input", "", "", {
    id: "connectGoogleRuntime",
    spellcheck: "false",
    placeholder: "serviceAccount:signops-runtime@PROJECT.iam.gserviceaccount.com",
  });
  const projectLabel = el("label", "Google Cloud project ID");
  projectLabel.append(googleProject);
  const runtimeLabel = el("label", "SignOps runtime identity");
  runtimeLabel.append(googleRuntime);

  const prepareBtn = el("button", "Prepare Microsoft 365 script", "btn primary", { type: "button", id: "connectM365PrepareBtn" });
  const rotateBtn = el("button", "Replace the Microsoft certificate", "btn", { type: "button", id: "connectM365RotateBtn" });
  const googleCmdBtn = el("button", "Show Google Cloud Shell command", "btn", { type: "button", id: "connectGoogleCommandBtn" });
  const syncHint = el("p", "", "meta");
  syncHint.id = "connectSyncHint";
  syncHint.hidden = true;

  const m365Card = el("div", "", "card");
  const m365Actions = el("div", "", "inline-form");
  m365Actions.append(prepareBtn, rotateBtn);
  m365Card.append(
    el("strong", "Microsoft 365 (Entra ID)"),
    para("Read-only User.Read.All and GroupMember.Read.All. The private certificate stays on this server; the script uploads only the public certificate. Run it on Windows or macOS with a browser — never a device code, Cloud Shell, or Linux."),
    para("Install once: Install-Module Microsoft.Graph -Scope CurrentUser"),
    m365Actions,
    m365Script,
    m365Form,
  );

  const googleCard = el("div", "", "card");
  const googleActions = el("div", "", "inline-form");
  googleActions.append(googleCmdBtn);
  googleCard.append(
    el("strong", "Google Workspace"),
    para("Keyless connection. Run the Cloud Shell command, then paste the service account email and Customer ID (starts with C)."),
    projectLabel,
    runtimeLabel,
    googleActions,
    googleCommand,
    googleForm,
  );

  const csvCard = el("div", "", "card");
  csvCard.append(
    el("strong", "CSV instead"),
    para("You can skip directory connect and import licensed users from a CSV on Employees."),
    el("a", "Open Employees", "btn", { href: "/#people" }),
  );

  const envCard = el("div", "", "card");
  envCard.append(
    el("strong", "Already configured on the server?"),
    para("Advanced installs can set M365_TENANT_ID, M365_CLIENT_ID and M365_CLIENT_CERT_PATH (or the Google keyless variables) in the environment. This page then shows Connected and Sync is available. Details: docs/self-hosted-setup.md."),
  );

  root.append(
    el("h1", "Connect a directory"),
    para(
      "Connect Microsoft 365 or Google Workspace for a read-only pull of licensed users, groups and OUs. "
      + "This page talks to SignOps connect APIs — it does not only bounce you back to Overview.",
      "lede",
    ),
    issues,
    m365Card,
    googleCard,
    csvCard,
    envCard,
    syncHint,
  );

  async function refreshStatus() {
    const data = await api("/api/connect/status");
    clear(issues);
    for (const issue of data.issues || []) {
      const card = el("div", "", "card");
      card.append(el("strong", "Cannot finish connect on this host"), para(issue.message));
      if (issue.docs) card.append(para(`See ${String(issue.docs).replace(/^\/+/, "")} for the next step.`));
      issues.append(card);
    }
    prepareBtn.disabled = !data.can_prepare_m365;
    rotateBtn.disabled = !data.can_prepare_m365;
    if (!data.can_prepare_m365) {
      prepareBtn.title = "Persistent certificate storage is required first.";
    } else {
      prepareBtn.removeAttribute("title");
    }
    const saved = data.saved || {};
    if (saved.m365_tenant_id) tenant.value = saved.m365_tenant_id;
    if (saved.m365_client_id) client.value = saved.m365_client_id;
    if (saved.google_service_account_email) email.value = saved.google_service_account_email;
    if (saved.google_customer_id) customer.value = saved.google_customer_id;
    if (saved.m365_tenant_id && saved.m365_client_id) m365Form.hidden = false;
    if (saved.google_service_account_email && saved.google_customer_id) googleForm.hidden = false;
    const connected = (data.providers || []).some((p) => p.configured);
    if (connected) {
      syncHint.hidden = false;
      clear(syncHint);
      syncHint.append(
        document.createTextNode("Directory credentials are configured. "),
        el("a", "Open Directory sync", "btn", { href: "#sync" }),
        document.createTextNode(" to run Sync now."),
      );
    }
    return data;
  }

  prepareBtn.addEventListener("click", async () => {
    setStatus("Preparing Microsoft 365 script…");
    try {
      const data = await api("/api/connect/m365/prepare", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      showBox(m365Script, data.script || "");
      m365Form.hidden = false;
      setStatus(
        "Script ready. Run it on your computer, grant admin consent, then enter the Tenant ID and Client ID below.",
        "ok",
      );
    } catch (err) {
      setStatus(err.message, "err");
    }
  });

  rotateBtn.addEventListener("click", async () => {
    if (!window.confirm("Replace the Microsoft 365 private key now? The current key stops working immediately. Upload the new certificate before directory sync can run again.")) return;
    setStatus("Replacing the Microsoft certificate…");
    try {
      const data = await api("/api/connect/m365/rotate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: true }),
      });
      showBox(m365Script, data.script || "");
      m365Form.hidden = false;
      setStatus("New certificate ready. Re-run the script, then save the IDs again.", "ok");
    } catch (err) {
      setStatus(err.message, "err");
    }
  });

  m365Form.addEventListener("submit", async (event) => {
    event.preventDefault();
    setStatus("Saving Microsoft 365 IDs and validating…");
    try {
      await api("/api/connect/m365/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tenant_id: tenant.value, client_id: client.value }),
      });
      const result = await api("/api/connect/m365/validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      setStatus(result.message || "Microsoft 365 connected.", "ok");
      await refreshStatus();
      if (onConnected) await onConnected();
    } catch (err) {
      setStatus(err.message, "err");
    }
  });

  googleCmdBtn.addEventListener("click", async () => {
    setStatus("Loading Google Cloud Shell command…");
    try {
      const params = new URLSearchParams({
        project_id: googleProject.value.trim(),
        runtime_principal: googleRuntime.value.trim(),
      });
      const data = await api(`/api/connect/google/command?${params}`);
      showBox(googleCommand, `${data.command || ""}\n\n${data.warning || ""}`.trim());
      googleForm.hidden = false;
      setStatus("Command ready. Run it in Google Cloud Shell, then save the email and Customer ID.", "ok");
    } catch (err) {
      setStatus(err.message, "err");
    }
  });

  googleForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setStatus("Saving Google connection and validating…");
    try {
      await api("/api/connect/google/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          service_account_email: email.value,
          customer_id: customer.value,
        }),
      });
      const result = await api("/api/connect/google/validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      setStatus(result.message || "Google Workspace connected.", "ok");
      await refreshStatus();
      if (onConnected) await onConnected();
    } catch (err) {
      setStatus(err.message, "err");
    }
  });

  return refreshStatus();
}
