// Guided directory connect for /#connect. Uses /api/connect/* only.
// Never renders secrets; script and public certificate PEM are shown as textContent.

import { button, el } from "./common.js";
import { confirmAction } from "./confirm.js";
import {
  GOOGLE_DWD_WARNING,
  advancedDisclosure,
  clear,
  commandBlock,
  disclosure,
  failClosedBanner,
  para,
  progress,
  readonlyMono,
  scriptBlock,
  statusPill,
  warnCallout,
} from "./directory-connect-ui.js";

export function connectHref() {
  return "/#connect";
}

const CHOICES = [
  { id: "m365", title: "Microsoft 365", body: "Entra ID read-only sync with a certificate on this server." },
  { id: "google", title: "Google Workspace", body: "Keyless Cloud Shell setup, then paste the service account email." },
  { id: "csv", title: "Upload a CSV", body: "Skip directory connect and import licensed users on Employees." },
];

export function renderConnectPanel(root, {
  api,
  setStatus,
  go = () => {},
  onConnected,
}) {
  clear(root);
  let choice = null;
  let status = null;
  let m365Step = 1;
  let m365Script = "";
  let googleStep = 1;
  let googleCommand = "";
  let googleProjectId = "";

  const bannerSlot = el("div", "", "connect-banner-slot");
  const body = el("div", "", "connect-body");
  const footer = el("div", "", "connect-footer");

  root.append(
    el("h1", "Connect a directory"),
    para("Connect Microsoft 365 or Google Workspace for a read-only pull of licensed users, groups and OUs.", "lede"),
    bannerSlot,
    body,
    footer,
  );

  function blocked() {
    return !!(status?.issues?.length);
  }

  function m365Connected() {
    return (status?.providers || []).some((p) => p.provider === "m365" && p.configured);
  }

  function googleConnected() {
    return (status?.providers || []).some((p) => p.provider === "google" && p.configured);
  }

  function renderBanner() {
    clear(bannerSlot);
    if (blocked()) bannerSlot.append(failClosedBanner(go));
  }

  function renderFooter() {
    clear(footer);
    footer.append(advancedDisclosure());
  }

  function renderChooser() {
    clear(body);
    const grid = el("div", "", "connect-choices");
    for (const item of CHOICES) {
      const off = blocked() && item.id !== "csv";
      // No `.card` here: its white surface overrides the fail-closed disabled look.
      const card = el("button", "", `connect-choice${off ? " is-disabled" : ""}`, {
        type: "button",
        "data-choice": item.id,
        disabled: off ? true : undefined,
        "aria-disabled": off ? "true" : "false",
      });
      card.append(el("strong", item.title), para(item.body));
      card.addEventListener("click", (event) => {
        if (off || card.disabled || card.getAttribute("aria-disabled") === "true") {
          event.preventDefault();
          event.stopPropagation();
          return;
        }
        if (item.id === "csv") {
          go("people");
          return;
        }
        // Fail-closed: never enter a directory flow on this host.
        if (blocked()) return;
        choice = item.id;
        if (item.id === "m365") m365Step = m365Script ? Math.max(m365Step, 2) : 1;
        if (item.id === "google") googleStep = googleCommand ? Math.max(googleStep, 2) : 1;
        paint();
      });
      grid.append(card);
    }
    body.append(grid);
  }

  function changeLink() {
    const link = button("Change", "link-btn", () => {
      if (blocked()) return;
      choice = null;
      paint();
    });
    if (blocked()) link.disabled = true;
    return link;
  }

  function lockControls(rootNode) {
    if (!blocked()) return;
    for (const node of rootNode.querySelectorAll("button, input, select, textarea, a.link-btn")) {
      node.disabled = true;
      node.setAttribute("aria-disabled", "true");
      if (node.tagName === "A") node.setAttribute("tabindex", "-1");
    }
  }

  async function loadGrantScript() {
    const data = await api("/api/connect/m365/exchange-grant-script");
    return data.script || "";
  }

  function renderExchangeCard() {
    const ex = status?.exchange || {};
    if (!m365Connected()) {
      return el(
        "p",
        "Exchange delegates (optional) · available after you connect Microsoft 365",
        "meta connect-exchange-locked",
      );
    }
    const card = el("div", "", "card connect-card connect-exchange-card");
    const head = el("div", "", "connect-exchange-head");
    const titleRow = el("div", "", "connect-exchange-title-row");
    titleRow.append(
      el("h3", "Exchange delegates", "connect-exchange-title"),
      el("span", "Optional", "badge connect-optional-label"),
    );
    const on = !!ex.enabled;
    head.append(titleRow, statusPill(on ? "On" : "Off", on ? "ok" : ""));
    card.append(
      head,
      para("Refreshes mailbox delegates (user and shared) for Send As and Send on Behalf during directory sync."),
      para("Read-only, never changes mailboxes, permissions or mail flow."),
    );
    const setupBody = el("div", "", "connect-exchange-setup");
    setupBody.append(para("Loading grant script…", "meta"));
    const setup = disclosure("Show setup steps", [setupBody], "connect-advanced connect-exchange-setup-details");
    setup.addEventListener("toggle", async () => {
      if (!setup.open || setupBody.dataset.loaded === "1") return;
      try {
        const script = await loadGrantScript();
        setupBody.replaceChildren(
          para("On Windows, macOS, or Linux with a desktop browser and Entra + Exchange admin rights, run this script with your Client ID."),
          scriptBlock(script, setStatus, {
            title: "scripts/grant-m365-exchange-read.ps1",
            filename: "grant-m365-exchange-read.ps1",
          }),
          para("Permissions can take a few minutes to propagate after the grant finishes."),
          para("The first Exchange pass is a preview; confirm it on Directory sync before delegates change."),
        );
        setupBody.dataset.loaded = "1";
      } catch (err) {
        setupBody.replaceChildren(para(err.message || "Couldn't load the grant script.", "meta"));
        setStatus(err.message, "err");
      }
    });
    card.append(
      setup,
      disclosure("Advanced", [
        para(`Host env: ${ex.env_enable || "M365_EXCHANGE_DELEGATE_SYNC=1"}`),
        para(`Host env: ${ex.env_organization || "M365_EXCHANGE_ORGANIZATION=example.onmicrosoft.com"} (primary *.onmicrosoft.com domain).`),
        para("Install pwsh and ExchangeOnlineManagement on the SignOps host if this server runs sync."),
        para(ex.reason || ""),
      ], "connect-advanced connect-exchange-advanced"),
    );
    return card;
  }

  function renderM365() {
    clear(body);
    // Fail-closed: bounce back to chooser instead of a live flow.
    if (blocked()) {
      choice = null;
      renderChooser();
      return;
    }
    if (m365Script && m365Step < 3) m365Step = 3;
    const connected = m365Connected();
    // Step beyond Validate so all four marks show done when credentials are configured.
    if (connected) m365Step = 5;
    const head = el("div", "", "connect-flow-head");
    const title = el("div", "", "connect-flow-title");
    title.append(el("h2", "Microsoft 365"));
    if (connected) title.append(statusPill("Connected", "ok"));
    head.append(title, changeLink());
    body.append(head, progress([
      "Prepare script",
      "Run it on Windows or macOS and grant admin consent",
      "Paste Tenant ID and Client ID",
      "Validate",
    ], m365Step));

    const card = el("div", "", "card connect-card");
    card.append(
      para("Read-only User.Read.All and GroupMember.Read.All. The private certificate stays on this server. Run the script on Windows or macOS with a browser — never Cloud Shell or Linux."),
      para("Install once:"),
      readonlyMono("Install-Module Microsoft.Graph -Scope CurrentUser", setStatus),
    );

    const prepareBtn = button(
      connected || m365Script ? "Regenerate script" : "Prepare Microsoft 365 script",
      connected || m365Script ? "btn" : "btn primary",
      async () => {
        try {
          const data = await api("/api/connect/m365/prepare", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: "{}",
          });
          m365Script = data.script || "";
          m365Step = 2;
          paint();
        } catch (err) {
          setStatus(err.message, "err");
        }
      },
      { id: "connectM365PrepareBtn" },
    );
    prepareBtn.disabled = !status?.can_prepare_m365;

    if (connected) {
      const actions = el("div", "", "connect-connected-actions");
      const syncBtn = el("a", "Open Directory sync", "btn primary", { href: "/#sync", id: "connectM365OpenSync" });
      const rotateBtn = button("Replace the Microsoft certificate", "btn", async () => {
        const confirmed = await confirmAction({
          title: "Replace the Microsoft certificate?",
          message: "Replace the Microsoft 365 private key now? The current key stops working immediately. Upload the new certificate before directory sync can run again.",
          action: "Replace certificate",
          danger: true,
        });
        if (!confirmed) return;
        try {
          const data = await api("/api/connect/m365/rotate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ confirm: true }),
          });
          m365Script = data.script || "";
          m365Step = 2;
          paint();
        } catch (err) {
          setStatus(err.message, "err");
        }
      }, { id: "connectM365RotateBtn" });
      rotateBtn.disabled = !status?.can_prepare_m365;
      actions.append(syncBtn, prepareBtn, rotateBtn);
      card.append(actions);
      if (m365Script) card.append(scriptBlock(m365Script, setStatus));
    } else {
      card.append(prepareBtn);
      if (m365Script) {
        card.append(scriptBlock(m365Script, setStatus));
        const form = el("form", "", "inline-form connect-ids", { id: "connectM365SaveForm", autocomplete: "off" });
        const tenant = el("input", "", "", {
          id: "connectM365Tenant", name: "tenant_id", required: true, spellcheck: "false",
          value: status?.saved?.m365_tenant_id || "",
        });
        const clientField = el("input", "", "", {
          id: "connectM365Client", name: "client_id", required: true, spellcheck: "false",
          value: status?.saved?.m365_client_id || "",
        });
        const tenantLabel = el("label", "Tenant ID");
        tenantLabel.append(tenant);
        const clientLabel = el("label", "Client ID");
        clientLabel.append(clientField);
        const submit = el("button", "Save and validate", "btn primary", { type: "submit", id: "connectM365ValidateBtn" });
        const locked = !status?.can_save_directory;
        submit.disabled = locked;
        tenant.disabled = locked;
        clientField.disabled = locked;
        form.append(tenantLabel, clientLabel, submit);
        form.addEventListener("submit", async (event) => {
          event.preventDefault();
          m365Step = 4;
          paint();
          try {
            await api("/api/connect/m365/save", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ tenant_id: tenant.value, client_id: clientField.value }),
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
            m365Step = 3;
            paint();
          }
        });
        card.append(form);
      }
    }

    body.append(card, renderExchangeCard());
    lockControls(body);
  }

  function renderGoogle() {
    clear(body);
    if (blocked()) {
      choice = null;
      renderChooser();
      return;
    }
    if (googleCommand && googleStep < 3) googleStep = 3;
    if (googleConnected()) googleStep = 4;
    const head = el("div", "", "connect-flow-head");
    head.append(el("h2", "Google Workspace"), changeLink());
    body.append(head, progress([
      "Project ID",
      "Show the Cloud Shell command",
      "Paste service account email and Customer ID",
      "Validate",
    ], googleStep));

    const card = el("div", "", "card connect-card");
    if (!googleProjectId && status?.google?.project_id) googleProjectId = status.google.project_id;
    const project = el("input", "", "", {
      id: "connectGoogleProject", spellcheck: "false", value: googleProjectId,
    });
    project.addEventListener("input", () => { googleProjectId = project.value; });
    const projectLabel = el("label", "Google Cloud project ID");
    projectLabel.append(project);
    const runtimeLabel = el("label", "SignOps runtime identity");
    runtimeLabel.append(readonlyMono(status?.google?.runtime_principal || "", setStatus));

    const cmdBtn = button("Show Google Cloud Shell command", "btn primary", async () => {
      try {
        googleProjectId = project.value.trim();
        const params = new URLSearchParams({
          project_id: googleProjectId,
          runtime_principal: (status?.google?.runtime_principal || "").trim(),
        });
        const data = await api(`/api/connect/google/command?${params}`);
        googleCommand = data.command || "";
        googleStep = 3;
        paint();
      } catch (err) {
        setStatus(err.message, "err");
      }
    }, { id: "connectGoogleCommandBtn" });

    card.append(
      para("Keyless connection. Run the Cloud Shell command, then paste the service account email and Customer ID (starts with C)."),
      projectLabel,
      runtimeLabel,
      warnCallout(GOOGLE_DWD_WARNING),
      cmdBtn,
    );

    if (googleCommand) {
      card.append(commandBlock(googleCommand, setStatus));
      const form = el("form", "", "inline-form connect-ids", { id: "connectGoogleSaveForm", autocomplete: "off" });
      const email = el("input", "", "", {
        id: "connectGoogleEmail", name: "service_account_email", required: true, spellcheck: "false",
        value: status?.saved?.google_service_account_email || "",
      });
      const customer = el("input", "", "", {
        id: "connectGoogleCustomer", name: "customer_id", required: true, spellcheck: "false",
        placeholder: "C…", value: status?.saved?.google_customer_id || "",
      });
      const locked = !status?.can_save_directory;
      email.disabled = locked;
      customer.disabled = locked;
      const emailLabel = el("label", "Service account email");
      emailLabel.append(email);
      const customerLabel = el("label", "Customer ID");
      customerLabel.append(customer);
      const submit = el("button", "Save and validate", "btn primary", { type: "submit", id: "connectGoogleValidateBtn" });
      submit.disabled = locked;
      form.append(emailLabel, customerLabel, submit);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        googleStep = 4;
        paint();
        try {
          await api("/api/connect/google/save", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ service_account_email: email.value, customer_id: customer.value }),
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
          googleStep = 3;
          paint();
        }
      });
      card.append(form);
    }

    body.append(card);
    lockControls(body);
  }

  function paint() {
    renderBanner();
    renderFooter();
    if (blocked()) choice = null;
    if (!choice) renderChooser();
    else if (choice === "m365") renderM365();
    else if (choice === "google") renderGoogle();
  }

  async function refreshStatus() {
    status = await api("/api/connect/status");
    if (status?.saved?.m365_tenant_id && status?.saved?.m365_client_id && m365Script) m365Step = Math.max(m365Step, 3);
    if (status?.saved?.google_service_account_email && status?.saved?.google_customer_id && googleCommand) {
      googleStep = Math.max(googleStep, 3);
    }
    if (m365Connected()) m365Step = 4;
    if (googleConnected()) googleStep = 4;
    paint();
    return status;
  }

  return refreshStatus();
}
