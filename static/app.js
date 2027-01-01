import {
  $, $$, api, button, download, el, endSession, jsonBody, num, onAuthLost, option, plural, rawFetch, reloadWhenRestored, sandboxFrame, setCsrf, setStatus, setToken, SIGN_OUT_FAILED,
} from "./common.js";
import { clearPreviewCache, discardDraft, draftChanges, fillPreview, initRules, loadRules, openExplain, ruleLabel, rulesSnapshot, rulesAvailable, showRules } from "./rules.js";
import { activeRoute, initShell, revealConsole, routeCommands, showRoute } from "./shell.js";
import { closePalette, initPalette } from "./palette.js";
import { confirmAction } from "./confirm.js";
import { clearDashboard, initDashboard, showDashboard } from "./dashboard.js";
import { channelForProvider, coverage, tenantProvider } from "./overview.js";
import { blankDocument, clearSignatures, initSignatures, showSignatures } from "./signatures.js";
import { loadDesigner, openDesigner } from "./designer-host.js";
import { clearAccess, initAccess, showAccess } from "./access.js";
import { closeInspector, inspectEmployee } from "./inspector.js";
import { clearGuide, initGuide, showGuide } from "./guide.js";
import { loadAudit, openAuditWith, renderShell as renderAuditShell } from "./audit.js";
import { renderConnectPanel } from "./directory-connect.js";
import { loadDirectory, syncServerRuleNav } from "./directory.js";

const SAMPLE_VALUE = "__sample__";
const HEX = /^#[0-9A-Fa-f]{6}$/;

let state = {
  org: null,
  templates: [],
  employees: [],
  legal: [],
  assets: [],
  brandKits: [],
  lastHtml: "",
  lastPlain: "",
  rulesEnabled: false, // 2c routes need SIGNOPS_ADMIN_TOKEN configured on the server
  peoplePage: 1,
  sessionUnlocked: false,
  localSession: false,
  localLogin: false,
  previewIsSample: false,
  templatePreviewVariant: "full",
  outlookAddin: "off",
};
let auditReady = false;
let templatePreviewTimer = null;
const SCREENS = { dashboard: showDashboard, setup: showGuide, signatures: showSignatures, access: showAccess };

async function showConnect() {
  const root = $("#connectPanel");
  if (!root) return;
  try {
    await renderConnectPanel(root, {
      api,
      setStatus,
      go: activateTab,
      onConnected: async () => {
        state.dirStatus = await api("/api/directory/status");
      },
    });
  } catch (err) {
    root.replaceChildren(el("h1", "Connect a directory"), el("p", err.message || "Connect failed to load.", "status err"));
    setStatus(err.message, "err");
  }
}

function activateTab(name, { load = true } = {}) {
  showRoute(name);
  if (!load || !state.org || !state.sessionUnlocked) return;
  SCREENS[name]?.();
  if (name === "connect") showConnect();
  if (name === "rules") showRules();
  if (name === "audit") {
    if (!auditReady) {
      renderAuditShell();
      auditReady = true;
    }
    loadAudit();
  }
  if (name === "template") refreshTemplatePreview();
  if (name === "preview") {
    updatePreviewActions();
    if ($("#previewEmployee").value) refreshPreview();
  }
  if (name === "rollout" && state.org) renderRolloutConnectors();
  if (name === "sync" || name === "gmailPush" || name === "serverRule") loadDirectory();
}

function reloadActiveScreen() {
  const name = activeRoute();
  if (!name) return;
  if (SCREENS[name] || ["audit", "connect", "sync", "gmailPush", "serverRule", "rules", "rollout"].includes(name)) {
    activateTab(name);
  }
}

initShell((name) => activateTab(name));
initPalette(paletteCommands);

// The last two add a legal footer only; they don't deliver signatures.
const CHANNELS = [["rolloutOutlook", "Outlook add-in", true], ["rolloutGmail", "Gmail push", true],
  ["rolloutServerRule", "Exchange Online notice", false], ["rolloutServerRuleGoogle", "Google Workspace notice", false]];

// Reuses the status that renderRolloutConnectors already worked out.
function currentDirStatus() {
  return rulesSnapshot().dirStatus || state.dirStatus || null;
}

function visibleChannels() {
  const provider = tenantProvider(currentDirStatus());
  return CHANNELS.filter(([id]) => channelForProvider(id, provider)).map(([id, name, delivers]) => {
    const b = document.getElementById(`${id}Status`);
    return { name, delivers, label: b?.textContent || "", kind: ["ok", "err"].find((k) => b?.classList.contains(k)) || "" };
  });
}

function overviewData() {
  const snap = rulesSnapshot();
  return { state, channels: visibleChannels(), ...snap, dirStatus: currentDirStatus() };
}
initDashboard({ read: overviewData, go: activateTab });
initAccess({ read: overviewData });
initGuide({
  read: overviewData,
  go: activateTab,
  editTemplate,
  fillPreview,
  importCsv: (file) => importCsv(file),
  uploadLogo: async (file) => {
    await uploadAsset(file, true);
    setStatus("Logo uploaded.", "ok");
  },
  saveOrg,
});

function paletteCommands() {
  if (!state.sessionUnlocked || !state.org) return [];
  return [
    ...routeCommands(activateTab),
    ...state.templates.map((t) => ({ label: t.name, group: "Signature", run: () => editTemplate(t.id) })),
    ...state.employees.map((e) => ({
      label: fullName(e), group: "Employee", keywords: e.email, searchOnly: true, run: () => findEmployee(e),
    })),
  ];
}

// Closes an open designer, asking first when it holds unsaved edits.
async function leaveDesigner() {
  if ($("#builderRoot").hidden) return true;
  if (designer.dirty && !(await confirmAction({
    title: "Discard unsaved design changes?",
    message: "Your edits in the designer haven't been saved.",
    action: "Discard changes",
    danger: true,
  }))) return false;
  closeVisualDesigner();
  return true;
}

async function editTemplate(id) {
  const tpl = state.templates.find((t) => t.id === id);
  if (!tpl || !(await leaveDesigner())) return false;
  fillTemplateForm(tpl);
  activateTab("template");
  return true;
}

initSignatures({
  read: overviewData,
  go: activateTab,
  fillPreview,
  edit: editTemplate,
  design: async (id) => {
    if (!$("#builderRoot").hidden && designer.id === id) activateTab("template");
    else if (await editTemplate(id)) openVisualDesigner();
  },
  create: async (blank) => {
    if (!(await leaveDesigner())) return;
    $("#templatePicker").value = "";
    fillTemplateForm(null);
    // Hide the classic form before the template tab paints so New Signature does not flash it.
    $("#classicTemplateLayout").hidden = true;
    document.body.classList.add("designer-open");
    activateTab("template");
    openVisualDesigner(blank ? { visual_json: blankDocument() } : { startWithGallery: true });
  },
  users: (id) => filterPeople("template", id),
  duplicate: async ([body, detach]) => {
    let saved = await api("/api/templates", jsonBody("POST", body));
    try {
      if (detach) saved = await api(`/api/templates/${saved.id}`, jsonBody("PATCH", detach));
    } finally {
      state.templates = await api("/api/templates");
      const editing = $("#templateForm").id.value;
      renderTemplatePicker(Number(editing));
      if (!editing) $("#templatePicker").value = "";
      renderRollout();
      renderPeopleFilters();
    }
    return saved;
  },
});

function findEmployee(emp) {
  filterPeople("q", emp.email);
}

function filterPeople(field, value) {
  const f = $("#peopleFilters");
  f.reset();
  f[field].value = String(value);
  state.peoplePage = 1;
  renderEmployees();
  activateTab("people");
}

initRules({
  getTemplates: () => state.templates,
  getEmployees: () => state.employees,
  reloadEmployees: async () => {
    state.employees = await api("/api/employees");
    renderEmployees();
  },
  activateTab,
  openAudit: ({ category, planId }) => {
    auditReady = true;
    activateTab("audit", { load: false });
    openAuditWith({ category, planId }); // renders the filters preset to this plan, then loads
  },
  onRulesChanged: async (server) => {
    // An applied plan can change the org default; keep the Template tab and labels in step.
    // Only the picker and the default checkbox are redrawn: unsaved edits in the form stay.
    try {
      const current = state.templates.find((t) => t.is_default)?.id ?? null;
      if (server && server.default_template_id !== current) {
        state.templates = await api("/api/templates");
        const editing = Number($("#templateForm").id.value) || null;
        const tpl = state.templates.find((t) => t.id === editing) || null;
        renderTemplatePicker(editing);
        if (!editing) $("#templatePicker").value = ""; // a new, unsaved template stays selected as new
        setDefaultControls(tpl, { keepChoice: true });
        renderRollout();
        renderPeopleFilters();
      }
    } catch (err) {
      setStatus(`Couldn't refresh templates: ${err.message}. Reload to see the new org default.`, "err");
    } finally {
      renderEmployees();
    }
  },
});

// 401/403 anywhere: the token or IT sign-in session is missing, wrong or expired. Drafts stay in memory.
onAuthLost((status) => {
  if (!state.adminRequired) return;
  if (state.localSession) {
    // A first-admin session is always an admin, so only a 401 means it has ended.
    if (status !== 401 || !state.sessionUnlocked) return;
    setCsrf("");
    $("#whoami").hidden = true;
    $("#whoamiName").textContent = "";
    setSessionUnlocked(false);
    if (!$("#builderRoot").hidden) closeVisualDesigner();
    for (const dlg of $$("dialog[open]")) dlg.close();
    document.body.classList.add("is-locked");
    $(".console-nav").inert = true;
    $("#authForm").hidden = false;
    $("#localLoginLink").hidden = !state.localLogin;
    setStatus("Your session ended. Sign in again (unsaved edits stay in this tab until you leave it).", "err");
    return;
  }
  setToken("");
  setCsrf("");
  setSessionUnlocked(false);
  if (state.sso) {
    $("#whoami").hidden = true;
    $("#signinBox").hidden = false;
    if (state.tokenAccepted) $("#authForm").hidden = false;
    setStatus("Your session ended. Sign in again (unsaved edits stay in this tab until you leave it).", "err");
    return;
  }
  $("#authForm").hidden = false;
  setStatus("Admin token required. Unlock to manage assignment rules.", "err");
});

function setSessionUnlocked(unlocked) {
  state.sessionUnlocked = !!unlocked;
  $("#paletteLaunch").hidden = !unlocked;
  $("#coverageMeta").hidden = !unlocked;
  if (!unlocked) {
    closePalette();
    if (state.org) $("#orgName").textContent = "IT-controlled signatures";
    clearDashboard();
    clearGuide();
    clearSignatures();
    clearAccess();
    closeInspector();
  } else if (state.org) reloadActiveScreen();
  const toggle = $("#sessionToggle");
  const label = $("#sessionToggleLabel");
  // Server sessions use Sign out only; the lock toggle is for in-memory admin-token unlock.
  if (!state.adminRequired || !$("#whoami").hidden) {
    toggle.hidden = true;
    return;
  }
  toggle.hidden = false;
  toggle.classList.toggle("is-unlocked", !!unlocked);
  toggle.classList.toggle("is-locked", !unlocked);
  toggle.setAttribute("aria-pressed", unlocked ? "true" : "false");
  toggle.setAttribute(
    "aria-label",
    unlocked ? "Unlocked — click to lock" : "Locked — click to unlock",
  );
  label.textContent = unlocked ? "Unlocked" : "Locked";
}

let signingOut = false;

// The one way out of a server session. Unsaved edits are settled first, so the browser's
// leave-page prompt can't keep a signed-out console on screen.
async function endServerSession() {
  if (signingOut) return;
  signingOut = true;
  try {
    if (!(await leaveDesigner())) return;
    if (draftChanges().count > 0 && !(await confirmAction({
      title: "Discard unsaved rule changes?",
      message: "Signing out discards your draft assignment rules.",
      action: "Discard and sign out",
      danger: true,
    }))) return;
    let next;
    try {
      next = await endSession(state.localSession);
    } catch {
      setStatus(SIGN_OUT_FAILED, "err");
      return;
    }
    discardDraft();
    setCsrf("");
    setSessionUnlocked(false);
    document.body.classList.add("is-locked");
    window.location.replace(next);
  } finally {
    signingOut = false;
  }
}

async function lockOrSignOutSession() {
  if (!$("#whoami").hidden || state.localSession) {
    await endServerSession();
    return;
  }
  setToken("");
  setCsrf("");
  setSessionUnlocked(false);
  if (state.sso) $("#signinBox").hidden = false;
  if (state.tokenConfigured && state.tokenAccepted !== false) {
    $("#authForm").hidden = false;
  }
  setStatus(
    state.tokenConfigured
      ? "Admin session locked. Enter the token again to continue."
      : "Signed out. Sign in again to continue.",
    "ok",
  );
}

function openUnlockPrompt() {
  if (state.sso) {
    $("#signinBox").hidden = false;
    $("#signinBox").scrollIntoView({ block: "nearest" });
  }
  if (state.tokenConfigured && state.tokenAccepted !== false) {
    const form = $("#authForm");
    form.hidden = false;
    form.querySelector('input[name="token"]')?.focus();
  }
}

$("#sessionToggle").addEventListener("click", () => {
  if (!state.adminRequired) return;
  if (state.sessionUnlocked) {
    lockOrSignOutSession();
    return;
  }
  openUnlockPrompt();
});

function normalizeHex(value) {
  const v = String(value || "").trim();
  if (HEX.test(v)) return v.toUpperCase();
  if (/^[0-9A-Fa-f]{6}$/.test(v)) return `#${v.toUpperCase()}`;
  return "";
}

function wireColorField(swatchSel, hexSel) {
  const swatch = $(swatchSel);
  const hex = $(hexSel);
  const syncHex = () => {
    hex.value = String(swatch.value || "").toUpperCase();
  };
  const syncSwatch = () => {
    const n = normalizeHex(hex.value);
    if (n) {
      swatch.value = n;
      hex.value = n;
    }
  };
  swatch.addEventListener("input", syncHex);
  hex.addEventListener("change", syncSwatch);
  hex.addEventListener("blur", syncSwatch);
  syncHex();
}

wireColorField("#primaryColorSwatch", "#primaryColorHex");
wireColorField("#accentColorSwatch", "#accentColorHex");
wireColorField("#brandKitPrimarySwatch", "#brandKitPrimaryHex");
wireColorField("#brandKitAccentSwatch", "#brandKitAccentHex");

$$("#fontPresets .chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    $("#fontStackInput").value = chip.dataset.font;
    $$("#fontPresets .chip").forEach((c) => c.classList.toggle("active", c === chip));
  });
});

function parseInternalDomainsInput(raw) {
  // Comma- or newline-separated; trim empties. Server validates and punycodes.
  return String(raw || "")
    .split(/[\n,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function fillOrgForm(org) {
  fillBrandFields(org);
  fillInternalFields(org);
}

function fillBrandFields(org) {
  const form = $("#orgForm");
  form.name.value = org.name || "";
  form.website_url.value = org.website_url || "";
  form.primary_color.value = org.primary_color || "#0B3D2E";
  form.accent_color.value = org.accent_color || "#C45C26";
  $("#primaryColorHex").value = String(form.primary_color.value).toUpperCase();
  $("#accentColorHex").value = String(form.accent_color.value).toUpperCase();
  form.font_stack.value = org.font_stack || "Arial, Helvetica, sans-serif";
  $$("#fontPresets .chip").forEach((c) => c.classList.toggle("active", c.dataset.font === form.font_stack.value));
}

function fillInternalFields(org) {
  const internal = $("#internalForm");
  const mode = org.internal_signature_mode || "same";
  internal.internal_signature_mode.value = ["same", "compact", "none"].includes(mode) ? mode : "same";
  const domains = Array.isArray(org.internal_domains) ? org.internal_domains : [];
  internal.internal_domains.value = domains.join(", ");
}

function brandKitLabel(kit) {
  return kit ? (kit.name || kit.brand_name || `Kit ${kit.id}`) : "Organization default";
}

function fillBrandKitLogoSelect(selectedId) {
  const sel = $("#brandKitLogo");
  const cur = selectedId == null || selectedId === "" ? "" : String(selectedId);
  sel.replaceChildren(option("", "Inherit organization logo"));
  for (const asset of state.assets) {
    sel.append(option(asset.id, `${asset.filename} (#${asset.id})`, String(asset.id) === cur));
  }
}

function fillTemplateBrandKitSelect(selectedId) {
  const sel = $("#templateBrandKit");
  if (!sel) return;
  const cur = selectedId == null || selectedId === "" ? "" : String(selectedId);
  sel.replaceChildren(option("", "Organization default (or domain / person)"));
  for (const kit of state.brandKits) {
    sel.append(option(kit.id, brandKitLabel(kit), String(kit.id) === cur));
  }
}

function resetBrandKitForm() {
  const form = $("#brandKitForm");
  form.id.value = "";
  form.name.value = "";
  form.brand_name.value = "";
  form.website_url.value = "";
  form.font_stack.value = "";
  form.email_domains.value = "";
  form.primary_color.value = "#0B3D2E";
  form.accent_color.value = "#C45C26";
  $("#brandKitPrimaryHex").value = "#0B3D2E";
  $("#brandKitAccentHex").value = "#C45C26";
  fillBrandKitLogoSelect("");
  $("#brandKitSaveBtn").textContent = "Add brand kit";
  $("#brandKitCancelBtn").hidden = true;
}

function fillBrandKitForm(kit) {
  const form = $("#brandKitForm");
  form.id.value = kit.id;
  form.name.value = kit.name || "";
  form.brand_name.value = kit.brand_name || "";
  form.website_url.value = kit.website_url || "";
  form.font_stack.value = kit.font_stack || "";
  const domains = Array.isArray(kit.email_domains) ? kit.email_domains : [];
  form.email_domains.value = domains.join(", ");
  form.primary_color.value = kit.primary_color || "#0B3D2E";
  form.accent_color.value = kit.accent_color || "#C45C26";
  $("#brandKitPrimaryHex").value = String(form.primary_color.value).toUpperCase();
  $("#brandKitAccentHex").value = String(form.accent_color.value).toUpperCase();
  fillBrandKitLogoSelect(kit.logo_asset_id);
  $("#brandKitSaveBtn").textContent = "Save brand kit";
  $("#brandKitCancelBtn").hidden = false;
}

function renderBrandKits() {
  const list = $("#brandKitList");
  list.replaceChildren();
  if (!state.brandKits.length) {
    list.append(el("p", "No brand kits yet. Organization brand is used for everyone.", "meta"));
    fillTemplateBrandKitSelect($("#templateBrandKit")?.value || "");
    return;
  }
  for (const kit of state.brandKits) {
    const card = el("article", "", "brand-kit-card");
    const head = el("div", "", "brand-kit-card-head");
    head.append(el("strong", brandKitLabel(kit)));
    const swatches = el("span", "", "brand-kit-swatches");
    const primary = el("span", "", "brand-kit-swatch");
    primary.style.background = kit.primary_color || "#0B3D2E";
    primary.title = kit.primary_color || "";
    const accent = el("span", "", "brand-kit-swatch");
    accent.style.background = kit.accent_color || "#C45C26";
    accent.title = kit.accent_color || "";
    swatches.append(primary, accent);
    head.append(swatches);
    card.append(head);
    card.append(el("p", kit.brand_name || "", "meta"));
    const domains = Array.isArray(kit.email_domains) ? kit.email_domains : [];
    if (domains.length) {
      const domainRow = el("div", "", "brand-kit-domains");
      for (const domain of domains) {
        domainRow.append(el("span", domain, "badge"));
      }
      card.append(domainRow);
    } else {
      card.append(el("p", "No email domains — assigned via person or template only.", "meta"));
    }
    const actions = el("div", "", "brand-kit-card-actions");
    actions.append(button("Edit", "btn ghost small", () => {
      fillBrandKitForm(kit);
      $("#brandKitName").focus();
    }));
    actions.append(button("Delete", "btn ghost small", async () => {
      const domains = new Set(kit.email_domains || []);
      const users = state.employees.filter((e) => e.active !== false && domains.has(e.email.split("@").pop().toLowerCase())).length;
      const confirmed = await confirmAction({
        title: `Delete ${brandKitLabel(kit)}?`,
        message: `${plural(users, "licensed user")} on this kit's email domains will use the next matching brand. This can't be undone.`,
        action: "Delete brand kit",
        danger: true,
      });
      if (!confirmed) return;
      try {
        await api(`/api/brand-kits/${kit.id}`, { method: "DELETE" });
        state.brandKits = await api("/api/brand-kits");
        state.templates = await api("/api/templates");
        state.employees = await api("/api/employees");
        clearPreviewCache();
        renderBrandKits();
        fillTemplateBrandKitSelect($("#templateForm")?.brand_kit_id?.value || "");
        renderEmployees();
        if ($("#brandKitId").value === String(kit.id)) resetBrandKitForm();
        setStatus(`Deleted brand kit ${brandKitLabel(kit)}.`, "ok");
        refreshTemplatePreview();
      } catch (err) {
        setStatus(err.message, "err");
      }
    }));
    card.append(actions);
    list.append(card);
  }
  fillTemplateBrandKitSelect($("#templateForm")?.brand_kit_id?.value || "");
}

// ---- custom file pickers ----------------------------------------------------------------

function wireFilePicker(picker) {
  const inputId = picker.dataset.for;
  const input = inputId ? document.getElementById(inputId) : picker.querySelector('input[type="file"]');
  const nameEl = picker.querySelector("[data-name]");
  const pickBtn = picker.querySelector("[data-pick]");
  if (!input || !nameEl || !pickBtn) return;
  const sync = () => {
    const file = input.files && input.files[0];
    nameEl.textContent = file ? file.name : "No file chosen";
    picker.classList.toggle("has-file", !!file);
    const form = input.closest("form");
    if (!form) return;
    const submit = form.querySelector('button[type="submit"]');
    if (submit) {
      submit.disabled = !file;
      submit.title = file ? "" : "Choose a file first.";
    }
  };
  pickBtn.addEventListener("click", () => input.click());
  input.addEventListener("change", sync);
  sync();
}

$$(".file-picker").forEach(wireFilePicker);

// ---- template editor: default is an explicit choice ----------------------------------------

function renderTemplatePicker(selectedId) {
  const sel = $("#templatePicker");
  sel.replaceChildren();
  for (const t of state.templates) {
    sel.append(option(t.id, `${t.name}${t.is_default ? " (org default)" : ""}`, t.id === selectedId));
  }
}

function syncCompactLegalToggle() {
  const form = $("#templateForm");
  const enabled = !!form.compact_reply_enabled.checked;
  form.compact_include_legal.disabled = !enabled;
  if (!enabled) form.compact_include_legal.checked = false;
  const label = $("#compactIncludeLegalLabel");
  if (label) label.classList.toggle("is-disabled", !enabled);
}

function setTemplatePreviewVariant(variant) {
  const kind = variant === "compact" ? "compact" : "full";
  state.templatePreviewVariant = kind;
  $$(".preview-variant-btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.variant === kind);
  });
  scheduleTemplatePreview();
}

function fillTemplateForm(tpl) {
  const form = $("#templateForm");
  const isNew = !tpl;
  form.id.value = isNew ? "" : tpl.id;
  form.name.value = isNew ? "" : tpl.name || "";
  form.cta_label.value = isNew ? "" : tpl.cta_label || "";
  form.cta_url.value = isNew ? "" : tpl.cta_url || "";
  form.show_logo.checked = isNew ? true : !!tpl.show_logo;
  form.show_photo.checked = isNew ? false : !!tpl.show_photo;
  form.social_website.checked = isNew ? true : !!tpl.social_website;
  form.social_linkedin.checked = isNew ? true : !!tpl.social_linkedin;
  form.social_x.checked = isNew ? false : !!tpl.social_x;
  form.compact_reply_enabled.checked = isNew ? false : !!tpl.compact_reply_enabled;
  form.compact_include_legal.checked = isNew ? false : !!tpl.compact_include_legal;
  form.locked.checked = isNew ? true : tpl.locked !== false;
  fillTemplateBrandKitSelect(isNew ? "" : tpl.brand_kit_id);
  syncCompactLegalToggle();
  setDefaultControls(tpl);
  if (!isNew) renderTemplatePicker(tpl.id);
  scheduleTemplatePreview();
}

// Only the "org default" checkbox and its help text. Used on its own after an applied plan moves
// the default, so unsaved edits to the other fields are never overwritten.
function setDefaultControls(tpl, { keepChoice = false } = {}) {
  const form = $("#templateForm");
  const isDefault = !!tpl && tpl.is_default;
  const wasLocked = form.is_default.disabled;
  form.is_default.checked = isDefault || (keepChoice && !wasLocked && form.is_default.checked);
  form.is_default.disabled = isDefault; // un-defaulting happens by making another template the default
  const help = $("#defaultHelp");
  help.replaceChildren();
  if (isDefault) {
    help.append(document.createTextNode(
      "This is the org default: the template for everyone no rule or override matches. To change it with a reviewed preview, use "
    ));
    const link = button("Assignment rules › Org default › Change", "link", () => activateTab("rules"));
    help.append(link);
    help.append(document.createTextNode("."));
  } else {
    help.textContent = "The org default is the template for everyone no rule or override matches. Making this template the default changes nobody's stored template: people on the old default show as pending drift on Assignment rules until you review and apply.";
  }
}

function templateDraftBody() {
  const form = $("#templateForm");
  const editing = state.templates.find((t) => t.id === Number(form.id.value)) || null;
  const variant = state.templatePreviewVariant === "compact" ? "compact" : "full";
  const kitRaw = form.brand_kit_id.value;
  const body = {
    name: form.name.value || "Draft",
    show_photo: form.show_photo.checked,
    show_logo: form.show_logo.checked,
    cta_label: form.cta_label.value,
    cta_url: form.cta_url.value,
    social_website: form.social_website.checked,
    social_linkedin: form.social_linkedin.checked,
    social_x: form.social_x.checked,
    locked: form.locked.checked,
    legal_notice_id: editing?.legal_notice_id ?? null,
    brand_kit_id: kitRaw ? Number(kitRaw) : null,
    include_legal: true,
    compact_include_legal: form.compact_reply_enabled.checked && form.compact_include_legal.checked,
    variant,
  };
  // Visual templates must preview their design JSON, not the classic field layout.
  if (editing?.editor_mode === "visual" && editing.visual_json) {
    body.editor_mode = "visual";
    body.visual_json = editing.visual_json;
  } else if (editing?.editor_mode === "raw_html" && editing.html_body) {
    body.editor_mode = "raw_html";
    body.html_body = editing.html_body;
    if (editing.compact_html) body.compact_html = editing.compact_html;
  }
  return body;
}

async function refreshTemplatePreview() {
  const card = $("#templatePreviewCard");
  const meta = $("#templatePreviewMeta");
  if (!card || !state.org) return;
  const variant = state.templatePreviewVariant === "compact" ? "compact" : "full";
  const editing = state.templates.find((t) => t.id === Number($("#templateForm").id.value)) || null;
  const mode = editing?.editor_mode === "visual"
    ? "Visual design"
    : editing?.editor_mode === "raw_html"
      ? "Raw HTML"
      : "Classic layout";
  meta.textContent = variant === "compact"
    ? `${mode} · Alex Sample (sample data) · Compact reply`
    : `${mode} · Alex Sample (sample data) · Full`;
  card.replaceChildren(el("p", "Loading preview…", "meta"));
  try {
    // Live form draft always uses the fixed sample person so toggles update before save.
    const data = await api("/api/templates/preview", jsonBody("POST", templateDraftBody()));
    const warnings = data.deliverability_warnings || [];
    const frame = sandboxFrame(data.preview_html || data.html, "Template live preview", "sandbox-frame");
    const badge = el(
      "button",
      warnings.length
        ? `Deliverability: ${warnings.length} warning${warnings.length === 1 ? "" : "s"}`
        : "Deliverability: OK",
      `btn ghost small deliverability-badge${warnings.length ? " is-warn" : ""}`,
      { type: "button", "aria-expanded": "false" },
    );
    const list = el("ul", "", "deliverability-list meta");
    list.hidden = true;
    for (const w of warnings) {
      list.append(el("li", `${w.code}: ${w.message}`));
    }
    if (!warnings.length) {
      list.append(el("li", "No deliverability warnings for this preview."));
    }
    badge.addEventListener("click", () => {
      list.hidden = !list.hidden;
      badge.setAttribute("aria-expanded", list.hidden ? "false" : "true");
    });
    card.replaceChildren(badge, list, frame);
  } catch (err) {
    card.replaceChildren(el("p", `Preview unavailable: ${err.message}`, "meta err-text"));
  }
}

function scheduleTemplatePreview() {
  clearTimeout(templatePreviewTimer);
  templatePreviewTimer = setTimeout(() => {
    if ($("#panel-template").classList.contains("active")) refreshTemplatePreview();
  }, 280);
}

$("#templatePicker").addEventListener("change", (e) => {
  fillTemplateForm(state.templates.find((t) => t.id === Number(e.target.value)));
});
$("#newTemplate").addEventListener("click", () => {
  $("#templatePicker").value = "";
  fillTemplateForm(null);
  $("#templateForm").name.focus();
});
$("#templateForm").addEventListener("input", scheduleTemplatePreview);
$("#templateForm").addEventListener("change", (e) => {
  if (e.target && e.target.name === "compact_reply_enabled") syncCompactLegalToggle();
  scheduleTemplatePreview();
});
$$(".preview-variant-btn").forEach((btn) => {
  btn.addEventListener("click", () => setTemplatePreviewVariant(btn.dataset.variant));
});

$("#templateForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const id = form.id.value;
  const kitRaw = form.brand_kit_id.value;
  const body = {
    name: form.name.value,
    cta_label: form.cta_label.value,
    cta_url: form.cta_url.value,
    show_photo: form.show_photo.checked,
    show_logo: form.show_logo.checked,
    social_website: form.social_website.checked,
    social_linkedin: form.social_linkedin.checked,
    social_x: form.social_x.checked,
    locked: form.locked.checked,
    compact_reply_enabled: form.compact_reply_enabled.checked,
    compact_include_legal: form.compact_reply_enabled.checked && form.compact_include_legal.checked,
    brand_kit_id: kitRaw ? Number(kitRaw) : null,
  };
  const makeDefault = form.is_default.checked && !form.is_default.disabled;
  if (makeDefault) body.is_default = true; // only when IT ticked it; never implied by saving
  try {
    const saved = id
      ? await api(`/api/templates/${id}`, jsonBody("PATCH", body))
      : await api("/api/templates", jsonBody("POST", { ...body, is_default: makeDefault }));
    state.templates = await api("/api/templates");
    clearPreviewCache();
    fillTemplateForm(state.templates.find((t) => t.id === saved.id));
    renderRollout();
    renderPeopleFilters();
    setStatus(makeDefault
      ? "Template saved and set as the org default. Nobody's stored template changed; review pending drift on Assignment rules."
      : "Template saved. Layout remains IT-locked.", "ok");
    if (state.rulesEnabled) loadRules();
    refreshTemplatePreview();
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// ---- Phase 5 Visual Designer (signops-designer package) ------------------------------------

// The open designer holds the template it saves to, independent of the Classic form.
let designer = { id: null, dirty: false, close() {} };

async function openVisualDesigner({ startWithGallery = false, ...draft } = {}) {
  const root = $("#builderRoot");
  const form = $("#templateForm");
  const id = Number(form?.id?.value) || null;
  const tpl = state.templates.find((t) => t.id === id) || {
    name: form?.name?.value || "New template", editor_mode: "visual", visual_json: null, ...draft,
  };
  try {
    const lib = await loadDesigner();
    designer.close();
    $("#classicTemplateLayout").hidden = true;
    root.hidden = false;
    document.body.classList.add("designer-open");
    $("#closeVisualDesigner").hidden = true;
    $("#openVisualDesigner").hidden = true;
    designer = openDesigner(root, lib, {
      tpl,
      gallery: startWithGallery,
      read: () => state,
      upload: (file) => uploadAsset(file, false),
      close: async (opts = {}) => {
        if (!(await leaveDesigner())) return;
        // More › Back to Classic form stays on the classic editor; ← Templates goes to the list.
        activateTab(opts.classic ? "template" : "signatures");
      },
      onSaved: async (saved) => {
        state.templates = await api("/api/templates");
        fillTemplateForm(state.templates.find((t) => t.id === saved.id));
        renderRollout();
        renderPeopleFilters();
        clearPreviewCache();
      },
    });
  } catch (err) {
    closeVisualDesigner();
    setStatus(`Visual Designer unavailable: ${err.message}`, "err");
  }
}

function closeVisualDesigner() {
  const root = $("#builderRoot");
  designer.close();
  designer = { id: null, dirty: false, close() {} };
  root.hidden = true;
  root.replaceChildren();
  document.body.classList.remove("designer-open");
  $("#classicTemplateLayout").hidden = false;
  $("#closeVisualDesigner").hidden = true;
  $("#openVisualDesigner").hidden = false;
  scheduleTemplatePreview();
}

$("#openVisualDesigner")?.addEventListener("click", () => openVisualDesigner());
$("#closeVisualDesigner")?.addEventListener("click", () => leaveDesigner());

// ---- legal, people, assets, rollout -------------------------------------------------------

function renderLegal() {
  const root = $("#legalHistory");
  if (!state.legal.length) {
    root.replaceChildren(el("p", "No legal versions yet.", "empty"));
    return;
  }
  root.replaceChildren();
  for (const n of state.legal) {
    const card = el("article", "", "card");
    card.append(el("strong", `${n.title} · v${n.version}${n.is_active ? " (active)" : ""}`));
    const flags = el("div", "", "flag-badges");
    if (n.apply_external) flags.append(el("span", "External mail", "flag-badge"));
    if (n.apply_internal) flags.append(el("span", "Internal mail", "flag-badge"));
    if (!n.apply_external && !n.apply_internal) flags.append(el("span", "No mail targets", "flag-badge"));
    card.append(flags);
    card.append(el("div", `Marker: ${n.dedup_marker}`, "meta"));
    card.append(sandboxFrame(n.body_html, `Legal notice v${n.version} preview`, "sandbox-frame legal-frame"));
    root.append(card);
  }
  const active = state.legal.find((n) => n.is_active) || state.legal[0];
  if (active) {
    const form = $("#legalForm");
    form.title.value = active.title;
    form.body_html.value = active.body_html;
    form.dedup_marker.value = active.dedup_marker;
    form.apply_external.checked = active.apply_external;
    form.apply_internal.checked = active.apply_internal;
  }
}

const PEOPLE_PAGE = 100;
const fullName = (emp) => [emp.first_name, emp.last_name].filter(Boolean).join(" ") || emp.display_name || "—";
const defaultTemplate = () => state.templates.find((t) => t.is_default) || null;

function assignedByLabel(emp) {
  switch (emp.template_source) {
    case "override": return "Override";
    case "legacy": return "Legacy pin";
    case "rule": return ruleLabel(emp.template_rule_id);
    default: return "Default";
  }
}

function templateLabel(emp) {
  if (emp.template_id === null || emp.template_id === undefined) {
    const d = defaultTemplate();
    return d ? `Org default (${d.name})` : "No template";
  }
  const t = state.templates.find((x) => x.id === emp.template_id);
  return t ? t.name : `Template #${emp.template_id}`;
}

function renderPeopleFilters() {
  const sel = $("#peopleFilters").template;
  const cur = sel.value;
  sel.replaceChildren(option("", "Any"));
  for (const t of state.templates) sel.append(option(t.id, t.name, String(t.id) === cur));
}

function filteredPeople() {
  const f = $("#peopleFilters");
  const q = f.q.value.trim().toLowerCase();
  const assigned = f.assigned.value;
  const tpl = f.template.value;
  const dflt = defaultTemplate();
  return state.employees.filter((emp) => {
    if (q && !`${fullName(emp)} ${emp.email}`.toLowerCase().includes(q)) return false;
    if (assigned && (emp.template_source || "default") !== assigned) return false;
    if (tpl) {
      const effective = emp.template_id ?? dflt?.id;
      if (String(effective) !== tpl) return false;
    }
    return true;
  });
}

function fillPreviewEmployeeSelect(keepValue) {
  const select = $("#previewEmployee");
  const keep = keepValue === undefined ? select.value : keepValue;
  select.replaceChildren(option(SAMPLE_VALUE, "Sample employee (Alex Sample)"));
  if (state.employees.length) {
    select.append(option("", "Select an employee…"));
    for (const emp of state.employees) {
      select.append(option(emp.id, `${fullName(emp)} <${emp.email}>`));
    }
  }
  const values = new Set([...select.options].map((o) => o.value));
  select.value = values.has(String(keep)) ? String(keep) : SAMPLE_VALUE;
  updatePreviewActions();
}

function updatePreviewActions() {
  const value = $("#previewEmployee").value;
  const isSample = value === SAMPLE_VALUE;
  const hasEmployee = value && value !== SAMPLE_VALUE;
  state.previewIsSample = isSample;
  $("#copyHtml").disabled = !(isSample || hasEmployee);
  $("#copyHtml").title = $("#copyHtml").disabled ? "Select a person before copying HTML." : "";
  $("#copyHtml").textContent = isSample ? "Copy sample HTML" : "Copy HTML";
  $("#bulkExport").disabled = state.employees.length === 0;
  $("#bulkExport").title = $("#bulkExport").disabled ? "Add licensed users before exporting." : "";
  $("#refreshPreview").disabled = !(isSample || hasEmployee);
}

function brandKitSelect(emp) {
  const kitSelect = el("select", "", "brand-kit-select");
  kitSelect.setAttribute("aria-label", `Brand kit for ${emp.email}`);
  kitSelect.append(option("", "Organization default", !emp.brand_kit_id));
  for (const kit of state.brandKits) {
    kitSelect.append(option(kit.id, brandKitLabel(kit), emp.brand_kit_id === kit.id));
  }
  return kitSelect;
}

function previewEmployee(emp) {
  $("#previewEmployee").value = String(emp.id);
  updatePreviewActions();
  activateTab("preview");
  refreshPreview();
}

function inspect(emp, opener) {
  const actions = [["Preview & export", () => previewEmployee(emp)]];
  if (state.rulesEnabled && rulesAvailable()) actions.push(["Why this signature?", () => openExplain(emp.id, opener)]);
  if (state.outlookAddin === "on") actions.push(["Delegates", () => openSharedMailbox(emp, opener)]);
  inspectEmployee(emp, { name: fullName(emp), template: templateLabel(emp), assignedBy: assignedByLabel(emp),
    brandKit: brandKitSelect(emp), actions, onSaved: clearPreviewCache });
}

function employeeActions(emp) {
  const cell = el("td", "", "actions");
  const box = el("details", "", "menu");
  const items = el("div", "", "menu-list");
  const item = (label, run, attrs = {}) => {
    items.append(button(label, "menu-item", (e) => {
      box.open = false;
      run(e);
    }, attrs));
  };
  item("Inspect", (e) => inspect(emp, e.currentTarget), { "aria-label": `Inspect ${emp.email}` });
  if (state.rulesEnabled && rulesAvailable()) {
    item("Why?", (e) => openExplain(emp.id, e.currentTarget), {
      "aria-label": `Why this template for ${emp.email}?`,
    });
  }
  if (state.outlookAddin === "on") {
    item("Delegates", (e) => openSharedMailbox(emp, e.currentTarget), {
      "aria-label": `Manage delegates for ${emp.email}`,
    });
  }
  const csvLike = !emp.source || emp.source === "csv" || emp.source === "m365";
  if (csvLike && emp.is_shared_mailbox) {
    item("Link to Microsoft 365", () => linkEmployeeM365(emp), {
      "aria-label": `Link ${emp.email} to Microsoft 365`,
    });
  }
  item("Preview", () => previewEmployee(emp), { "aria-label": `Preview signature for ${emp.email}` });
  box.append(el("summary", "…", "btn ghost small", { "aria-label": `Actions for ${emp.email}` }), items);
  box.addEventListener("toggle", () => {
    if (!box.open) return;
    for (const other of $$("#employeeTable details.menu")) {
      if (other !== box) other.open = false;
    }
  });
  cell.append(box);
  return cell;
}

function renderEmployees() {
  const { active, covered } = coverage(state.employees, state.templates);
  $("#coverageMeta").textContent = `${num(covered)} / ${num(active)} licensed users covered`;
  const tbody = $("#employeeTable tbody");
  const empty = $("#peopleEmpty");
  const emptyPanel = $("#peopleEmptyPanel");
  const loaded = $("#peopleLoaded");
  const hasPeople = state.employees.length > 0;
  emptyPanel.hidden = hasPeople;
  loaded.hidden = !hasPeople;
  fillPreviewEmployeeSelect($("#previewEmployee").value);

  if (!hasPeople) {
    tbody.replaceChildren();
    $("#peoplePager").replaceChildren();
    $("#peopleCount").textContent = "";
    return;
  }

  const rows = filteredPeople();
  const pages = Math.max(1, Math.ceil(rows.length / PEOPLE_PAGE));
  state.peoplePage = Math.min(state.peoplePage, pages);
  const start = (state.peoplePage - 1) * PEOPLE_PAGE;
  tbody.replaceChildren();
  for (const emp of rows.slice(start, start + PEOPLE_PAGE)) {
    const tr = el("tr", "", emp.active === false ? "dimmed" : "");
    const nameCell = el("td");
    nameCell.append(el("strong", fullName(emp)));
    if (emp.is_shared_mailbox) {
      nameCell.append(" ");
      nameCell.append(el("span", "Shared mailbox", "badge"));
    }
    tr.append(nameCell, el("td", emp.email), el("td", emp.job_title || "—"), el("td", emp.department || "—"));
    tr.append(el("td", templateLabel(emp)));
    tr.append(el("td", `${assignedByLabel(emp)}${emp.active === false ? " · Inactive" : ""}`));
    tr.append(employeeActions(emp));
    tbody.append(tr);
  }
  empty.textContent = "No people match these filters.";
  empty.hidden = rows.length > 0;
  $("#peopleCount").textContent = `${num(rows.length)} of ${num(state.employees.length)} people`;
  const pager = $("#peoplePager");
  pager.replaceChildren();
  if (pages > 1) {
    const prev = button("Previous", "btn ghost small", () => { state.peoplePage -= 1; renderEmployees(); });
    const next = button("Next", "btn ghost small", () => { state.peoplePage += 1; renderEmployees(); });
    prev.disabled = state.peoplePage <= 1;
    next.disabled = state.peoplePage >= pages;
    pager.append(prev, el("span", `Page ${state.peoplePage} of ${pages}`, "meta"), next);
  }
}

$("#peopleFilters").addEventListener("submit", (e) => e.preventDefault());
$("#peopleFilters").addEventListener("input", () => {
  state.peoplePage = 1;
  renderEmployees();
});

function personLabel(emp) {
  const name = fullName(emp).trim();
  return name ? `${name} · ${emp.email}` : emp.email;
}

async function linkEmployeeM365(emp) {
  const raw = window.prompt(
    "Microsoft 365 object id (GUID) for this shared mailbox:",
    "",
  );
  if (raw === null) return;
  const externalId = String(raw).trim();
  if (!externalId) return;
  try {
    const updated = await api(`/api/employees/${emp.id}/link-m365`, jsonBody("POST", { external_id: externalId }));
    Object.assign(emp, updated);
    state.employees = await api("/api/employees");
    renderEmployees();
    setStatus(`Linked ${emp.email} to Microsoft 365.`, "ok");
  } catch (err) {
    setStatus(err.message || "Could not link to Microsoft 365.", "err");
  }
}

async function openSharedMailbox(emp, opener) {
  const dlg = $("#sharedMailboxDialog");
  if (!dlg) return;
  dlg.replaceChildren();
  const head = el("div", "", "drawer-head");
  head.append(el("h2", "Shared & delegates", "", { id: "sharedMailboxDialogTitle" }));
  head.append(button("×", "drawer-close", () => dlg.close(), { "aria-label": "Close" }));
  const body = el("div", "", "drawer-body");
  dlg.append(head, body);
  body.append(el("p", personLabel(emp), "meta"));
  body.append(el(
    "p",
    "Authorize licensed users who may insert this address’s signature when they compose From: it "
    + "(mailbox delegates, user and shared — Send As / Send on Behalf). "
    + "Without an explicit delegate, a colleague’s address can never be used to fetch their signature.",
    "lede",
  ));

  const flagLabel = el("label", "", "check");
  const flag = el("input", "", "", { type: "checkbox" });
  flag.checked = !!emp.is_shared_mailbox;
  flagLabel.append(flag, document.createTextNode(" Treat this address as a shared mailbox"));
  body.append(flagLabel);
  body.append(el(
    "p",
    "The shared-mailbox badge is independent of delegates. Clearing it does not remove authorized delegates.",
    "meta",
  ));

  const syncField = el("div", "", "field");
  syncField.append(el("label", "Directory sync for this address", "meta"));
  const syncSelect = el("select", "", "input");
  const syncModes = [
    ["auto", "Auto — unlicensed disabled accounts may sync as shared; existing people are never promoted."],
    ["exclude", "Exclude — never treat as shared from directory sync."],
    ["force", "Force — keep as shared when seen in Microsoft 365 (IT override)."],
  ];
  for (const [value, label] of syncModes) {
    const opt = el("option", label, "", { value });
    syncSelect.append(opt);
  }
  syncSelect.value = emp.shared_mailbox_sync || "auto";
  syncField.append(syncSelect);
  body.append(syncField);

  const delegatesBox = el("div", "", "field");
  delegatesBox.append(el("p", "Licensed users who may insert this mailbox’s signature", "meta"));
  const list = el("div", "", "shared-delegate-list");
  delegatesBox.append(list);
  body.append(delegatesBox);

  const selected = new Set();
  let loaded = { delegates: [] };
  try {
    const data = await api(`/api/employees/${emp.id}/shared-mailbox-delegates`);
    for (const d of data.delegates || []) selected.add(d.employee_id);
  } catch (err) {
    setStatus(err.message || "Could not load delegates.", "err");
  }

  function renderDelegateChoices() {
    list.replaceChildren();
    const candidates = state.employees.filter((e) => e.id !== emp.id && e.active !== false && !e.is_shared_mailbox);
    if (!candidates.length) {
      list.append(el("p", "No other licensed users to assign as delegates.", "empty"));
      return;
    }
    for (const other of candidates) {
      const row = el("label", "", "check");
      const box = el("input", "", "", { type: "checkbox", value: String(other.id) });
      box.checked = selected.has(other.id);
      box.addEventListener("change", () => {
        if (box.checked) selected.add(other.id);
        else selected.delete(other.id);
      });
      row.append(box, document.createTextNode(personLabel(other)));
      list.append(row);
    }
  }
  renderDelegateChoices();

  const foot = el("div", "", "drawer-foot");
  const right = el("div", "", "right");
  right.append(button("Cancel", "btn ghost", () => dlg.close()));
  right.append(button("Save", "btn primary", async () => {
    try {
      const patch = {
        is_shared_mailbox: flag.checked,
        shared_mailbox_sync: syncSelect.value,
      };
      const updated = await api(`/api/employees/${emp.id}`, jsonBody("PATCH", patch));
      Object.assign(emp, updated);
      loaded = await api(
        `/api/employees/${emp.id}/shared-mailbox-delegates`,
        jsonBody("PUT", { delegate_ids: [...selected] }),
      );
      state.employees = await api("/api/employees");
      renderEmployees();
      const n = (loaded.delegates || []).length;
      setStatus(
        `Delegates saved · ${num(n)} licensed user${n === 1 ? "" : "s"}`
        + (flag.checked ? " · shared mailbox badge on." : "."),
        "ok",
      );
      dlg.close();
    } catch (err) {
      setStatus(err.message || "Could not save delegate settings.", "err");
    }
  }));
  foot.append(right);
  dlg.append(foot);
  if (typeof dlg.showModal === "function") dlg.showModal();
  else dlg.setAttribute("open", "");
  if (opener && typeof opener.focus === "function") {
    dlg.addEventListener("close", () => opener.focus(), { once: true });
  }
}

function renderAssets() {
  const root = $("#assetList");
  root.replaceChildren();
  if (!state.assets.length) {
    root.append(el("p", "No assets uploaded yet.", "empty"));
    return;
  }
  for (const a of state.assets) {
    const fig = el("figure", "", "asset");
    fig.append(el("img", "", "", { src: a.public_url, alt: a.filename }));
    const cap = el("figcaption", a.filename);
    cap.append(el("br"), el("span", a.provider));
    fig.append(cap);
    root.append(fig);
  }
}

function renderRollout() {
  const depts = [...new Set(state.employees.map((e) => e.department).filter(Boolean))].sort();
  const deptSelect = $("#assignDepartment");
  const keep = deptSelect.value;
  deptSelect.replaceChildren(option("", "Select a department…"));
  for (const d of depts) {
    const count = state.employees.filter((e) => e.department === d && e.active !== false).length;
    deptSelect.append(option(d, `${d} (${count})`, d === keep));
  }
  updateDeptMatchCount();
  const select = $("#assignTemplate");
  select.replaceChildren(...state.templates.map((t) => option(t.id, t.name, t.is_default)));
}

function setStatusBadge(elNode, label, kind = "") {
  if (!elNode) return;
  elNode.textContent = label;
  elNode.className = `badge status-badge${kind ? ` ${kind}` : ""}`;
}

function applyProviderChannels() {
  const provider = tenantProvider(currentDirStatus());
  for (const [id] of CHANNELS) {
    const card = document.getElementById(id);
    if (card) card.hidden = !channelForProvider(id, provider);
  }
  const hint = $("#rolloutProviderHint");
  if (hint) {
    hint.hidden = Boolean(provider);
    hint.textContent = "Connect a directory to see the delivery channels for this tenant.";
  }
}

async function renderRolloutConnectors() {
  applyProviderChannels();
  const outlookStatus = $("#rolloutOutlookStatus");
  const outlookHint = $("#rolloutOutlookHint");
  const manifestBtn = $("#downloadManifest");
  const addin = state.outlookAddin || "off";
  if (addin === "on") {
    setStatusBadge(outlookStatus, "Enabled", "ok");
    outlookHint.textContent = "Manifest ready. Deploy once in Microsoft 365 admin center → Settings → Integrated apps.";
    manifestBtn.disabled = false;
    manifestBtn.title = "";
  } else if (addin === "misconfigured") {
    setStatusBadge(outlookStatus, "Misconfigured", "err");
    outlookHint.textContent = "OUTLOOK_ADDIN_ENABLED is on, but client ID, tenant ID, or PUBLIC_BASE_URL is incomplete.";
    manifestBtn.disabled = true;
    manifestBtn.title = outlookHint.textContent;
  } else {
    setStatusBadge(outlookStatus, "Disabled", "");
    outlookHint.textContent = "Set OUTLOOK_ADDIN_ENABLED and the Entra app IDs on the server to turn this on.";
    manifestBtn.disabled = true;
    manifestBtn.title = outlookHint.textContent;
  }

  const gmailStatus = $("#rolloutGmailStatus");
  const gmailHint = $("#rolloutGmailHint");
  try {
    const gmail = await api("/api/gmail/status");
    if (gmail.configured) {
      setStatusBadge(gmailStatus, "Configured", "ok");
      gmailHint.textContent = `${num(gmail.eligible_users)} eligible licensed users · preview + confirm on Directory sync.`;
    } else {
      setStatusBadge(gmailStatus, "Not configured", "");
      const missing = (gmail.missing || []).join(", ");
      gmailHint.textContent = missing
        ? `Missing: ${missing}. Configure Google push credentials, then open Gmail push.`
        : "Configure Gmail push credentials on the server, then open Gmail push.";
    }
  } catch (err) {
    setStatusBadge(gmailStatus, "Unavailable", "err");
    gmailHint.textContent = err.status === 401 || err.status === 403
      ? "Unlock with the admin token to check Gmail push status."
      : `Couldn't load Gmail push status: ${err.message}`;
  }

  const ruleStatus = $("#rolloutServerRuleStatus");
  const ruleHint = $("#rolloutServerRuleHint");
  const ruleLink = $("#rolloutServerRuleLink");
  const googleStatus = $("#rolloutServerRuleGoogleStatus");
  const googleHint = $("#rolloutServerRuleGoogleHint");
  const googleLink = $("#rolloutServerRuleGoogleLink");
  try {
    const rule = await api("/api/server-rule/status");
    const markerOk = rule.marker?.state === "set";
    const notice = rule.notice;
    setStatusBadge(ruleStatus, "Available", "ok");
    if (!notice) {
      ruleHint.textContent = "No active legal notice yet. Publish one on Legal notice, then generate scripts.";
    } else if (!markerOk) {
      ruleHint.textContent = `Active notice “${notice.title}” v${notice.version}. Generate the org marker before scripts.`;
    } else {
      ruleHint.textContent = `Active notice “${notice.title}” v${notice.version} · marker set. Generate or update scripts on Directory sync.`;
    }
    ruleLink.hidden = false;

    try {
      const google = await api("/api/server-rule/google");
      setStatusBadge(googleStatus, "Available", "ok");
      if (!google.notice) {
        googleHint.textContent = "No active legal notice yet. Publish one, then download the Google runbook.";
      } else if (google.marker?.state !== "set") {
        googleHint.textContent = `Active notice “${google.notice.title}” v${google.notice.version}. Generate the org marker before the runbook.`;
      } else {
        googleHint.textContent = `Active notice “${google.notice.title}” v${google.notice.version} · marker set. Open Directory sync for the Append footer runbook.`;
      }
      googleLink.hidden = false;
    } catch (gerr) {
      setStatusBadge(googleStatus, "Unavailable", "err");
      googleHint.textContent = `Couldn't load Google Workspace notice status: ${gerr.message}`;
      googleLink.hidden = false;
    }
  } catch (err) {
    if (err.status === 404) {
      setStatusBadge(ruleStatus, "Disabled", "");
      ruleHint.textContent = "SERVER_RULE_ENABLED is off on this install. Turn it on to generate Exchange Online scripts.";
      ruleLink.hidden = true;
      setStatusBadge(googleStatus, "Disabled", "");
      googleHint.textContent = "SERVER_RULE_ENABLED is off on this install. Turn it on for Google Workspace Content compliance / Append footer.";
      googleLink.hidden = true;
    } else if (err.status === 401 || err.status === 403) {
      setStatusBadge(ruleStatus, "Unavailable", "err");
      ruleHint.textContent = "Admin access required to check the server-side legal notice.";
      ruleLink.hidden = false;
      setStatusBadge(googleStatus, "Unavailable", "err");
      googleHint.textContent = "Admin access required to check the Google Workspace legal notice.";
      googleLink.hidden = false;
    } else {
      setStatusBadge(ruleStatus, "Unavailable", "err");
      ruleHint.textContent = `Couldn't load server-side notice status: ${err.message}`;
      ruleLink.hidden = false;
      setStatusBadge(googleStatus, "Unavailable", "err");
      googleHint.textContent = "Microsoft 365 status failed; Google Workspace status not checked.";
      googleLink.hidden = false;
    }
  }
}

$("#downloadManifest").addEventListener("click", async () => {
  try {
    await download("/addin/outlook/manifest.xml", "signops-outlook-manifest.xml");
    setStatus("Outlook add-in manifest downloaded.", "ok");
  } catch (err) {
    setStatus(`Couldn't download the manifest: ${err.message}`, "err");
  }
});

function updateDeptMatchCount() {
  const dept = $("#assignDepartment").value;
  const meta = $("#deptMatchCount");
  const pinBtn = $("#assignPinBtn");
  if (pinBtn) pinBtn.disabled = !dept;
  if (!state.employees.length) {
    meta.textContent = "Import people first to choose a department.";
    return;
  }
  if (!dept) {
    meta.textContent = "Pinning sets an override for each matched licensed user in that department.";
    return;
  }
  const n = state.employees.filter((e) => e.department === dept && e.active !== false).length;
  meta.textContent = `Pinning sets an override for ${num(n)} matched licensed ${n === 1 ? "user" : "users"} in this department.`;
}

$("#assignDepartment").addEventListener("change", updateDeptMatchCount);
updateDeptMatchCount();

function showPreviewEmpty() {
  const pane = $("#previewPane");
  pane.replaceChildren();
  const box = el("div", "", "preview-empty");
  box.append(el("p", "No employee selected. Use Sample employee to preview without importing a CSV, or import people first.", "empty"));
  box.append(button("Go to Employees", "btn", () => activateTab("people")));
  pane.append(box);
  $("#htmlSource").textContent = "";
  $("#plainSource").textContent = "";
  state.lastHtml = "";
  state.lastPlain = "";
  updatePreviewActions();
}

async function loadAll() {
  const [org, templates, employees, legal, assets, brandKits] = await Promise.all([
    api("/api/org"),
    api("/api/templates"),
    api("/api/employees"),
    api("/api/legal"),
    api("/api/assets"),
    api("/api/brand-kits"),
  ]);
  let dirStatus = state.dirStatus || null;
  try {
    dirStatus = await api("/api/directory/status");
  } catch {
    dirStatus = state.dirStatus || null;
  }
  state = { ...state, org, templates, employees, legal, assets, brandKits, dirStatus };
  revealConsole(org.name);
  fillOrgForm(org);
  resetBrandKitForm();
  renderBrandKits();
  if ($("#builderRoot").hidden) fillTemplateForm(templates.find((t) => t.is_default) || templates[0] || null);
  else if (designer.id) fillTemplateForm(templates.find((t) => t.id === designer.id) || null);
  renderLegal();
  renderPeopleFilters();
  renderEmployees();
  renderAssets();
  renderRollout();
  await syncServerRuleNav();
  await renderRolloutConnectors();
  if (state.rulesEnabled) {
    await loadRules(); // People's "Assigned by" needs rule labels
    renderEmployees();
  }
  fillPreviewEmployeeSelect(employees.length ? String(employees[0].id) : SAMPLE_VALUE);
  await refreshPreview();
  refreshTemplatePreview();
  reloadActiveScreen();
}

const jsonPost = (path, body, method = "POST") => api(path, jsonBody(method, body));

// Refills only the form that owns these fields, so edits in the other one survive.
async function saveOrg(fields) {
  state.org = await api("/api/org", jsonBody("PATCH", fields));
  if ("internal_domains" in fields) fillInternalFields(state.org);
  else fillBrandFields(state.org);
  revealConsole(state.org.name);
  clearPreviewCache();
  setStatus("Organization brand saved.", "ok");
  refreshTemplatePreview();
}

$("#orgForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const primary = normalizeHex($("#primaryColorHex").value) || form.primary_color.value;
  const accent = normalizeHex($("#accentColorHex").value) || form.accent_color.value;
  if (!HEX.test(primary) || !HEX.test(accent)) {
    setStatus("Colors must be hex values like #1E3A2F.", "err");
    return;
  }
  form.primary_color.value = primary;
  form.accent_color.value = accent;
  try {
    await saveOrg({
      name: form.name.value,
      website_url: form.website_url.value,
      primary_color: primary,
      accent_color: accent,
      font_stack: form.font_stack.value,
    });
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#internalForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  try {
    await saveOrg({
      internal_signature_mode: form.internal_signature_mode.value || "same",
      internal_domains: parseInternalDomainsInput(form.internal_domains.value),
    });
    setStatus("Internal domains saved.", "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#brandKitCancelBtn").addEventListener("click", () => {
  resetBrandKitForm();
});

$("#brandKitForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const primary = normalizeHex($("#brandKitPrimaryHex").value) || form.primary_color.value;
  const accent = normalizeHex($("#brandKitAccentHex").value) || form.accent_color.value;
  if (!HEX.test(primary) || !HEX.test(accent)) {
    setStatus("Brand kit colors must be hex values like #1E3A2F.", "err");
    return;
  }
  form.primary_color.value = primary;
  form.accent_color.value = accent;
  const logoRaw = form.logo_asset_id.value;
  const font = form.font_stack.value.trim();
  const body = {
    name: form.name.value.trim(),
    brand_name: form.brand_name.value.trim(),
    website_url: form.website_url.value,
    primary_color: primary,
    accent_color: accent,
    font_stack: font || null,
    logo_asset_id: logoRaw ? Number(logoRaw) : null,
    email_domains: parseInternalDomainsInput(form.email_domains.value),
  };
  const id = form.id.value;
  try {
    if (id) {
      await api(`/api/brand-kits/${id}`, jsonBody("PATCH", body));
    } else {
      await api("/api/brand-kits", jsonBody("POST", body));
    }
    state.brandKits = await api("/api/brand-kits");
    clearPreviewCache();
    renderBrandKits();
    resetBrandKitForm();
    renderEmployees();
    setStatus(id ? "Brand kit updated." : "Brand kit created.", "ok");
    refreshTemplatePreview();
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#legalForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  try {
    await jsonPost("/api/legal", {
      title: form.title.value,
      body_html: form.body_html.value,
      dedup_marker: form.dedup_marker.value,
      apply_external: form.apply_external.checked,
      apply_internal: form.apply_internal.checked,
    });
    state.legal = await api("/api/legal");
    state.templates = await api("/api/templates");
    clearPreviewCache();
    renderLegal();
    setStatus("Legal notice published. Templates updated to active version.", "ok");
    refreshTemplatePreview();
  } catch (err) {
    setStatus(err.message, "err");
  }
});

async function importCsv(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  const result = await api("/api/employees/import", { method: "POST", body: fd });
  state.employees = await api("/api/employees");
  renderEmployees();
  renderRollout();
  setStatus(
    `Imported via ${result.provider}: ${result.created} created, ${result.updated} updated` +
      (result.conflicts ? `, ${result.conflicts} skipped (managed by directory sync).` : "."),
    "ok"
  );
  fillPreviewEmployeeSelect(state.employees[0] ? String(state.employees[0].id) : SAMPLE_VALUE);
  if (state.employees.length) await refreshPreview();
}

$("#csvForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const file = $("#csvFile").files[0];
  try {
    await importCsv(file);
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#csvFormEmpty").addEventListener("submit", async (e) => {
  e.preventDefault();
  const file = $("#csvFileEmpty").files[0];
  try {
    await importCsv(file);
  } catch (err) {
    setStatus(err.message, "err");
  }
});

async function uploadAsset(file, setAsLogo) {
  const fd = new FormData();
  fd.append("file", file);
  const asset = await api(`/api/assets?set_as_logo=${setAsLogo}`, { method: "POST", body: fd });
  state.assets = await api("/api/assets");
  state.org = await api("/api/org");
  clearPreviewCache();
  renderAssets();
  fillBrandKitLogoSelect($("#brandKitLogo").value);
  return asset;
}

$("#assetForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const file = form.file.files[0];
  if (!file) return;
  try {
    await uploadAsset(file, form.set_as_logo.checked);
    setStatus("Asset stored through AssetProvider (local). Email-safe URL ready.", "ok");
    form.reset();
    wireFilePicker(form.querySelector(".file-picker"));
    refreshTemplatePreview();
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// Default image type from the URL's file extension. The admin's own choice wins once they pick
// one, and the server still checks it (PNG, JPEG, GIF or WebP only).
const URL_IMAGE_TYPES = { png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp" };

function imageTypeFromUrl(value) {
  let path;
  try {
    path = new URL(value).pathname;
  } catch {
    return "";
  }
  const name = path.split("/").pop() || "";
  const dot = name.lastIndexOf(".");
  const ext = dot >= 0 ? name.slice(dot + 1).toLowerCase() : "";
  return Object.hasOwn(URL_IMAGE_TYPES, ext) ? URL_IMAGE_TYPES[ext] : "";
}

{
  const form = $("#assetUrlForm");
  form.content_type.addEventListener("change", () => {
    form.content_type.dataset.chosen = "1";
  });
  form.public_url.addEventListener("input", () => {
    if (form.content_type.dataset.chosen) return;
    const inferred = imageTypeFromUrl(form.public_url.value.trim());
    if (inferred) form.content_type.value = inferred;
  });
}

$("#assetUrlForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  try {
    await jsonPost("/api/assets/url", {
      public_url: form.public_url.value,
      filename: form.filename.value,
      content_type: form.content_type.value,
      set_as_logo: form.set_as_logo.checked,
    });
    state.assets = await api("/api/assets");
    state.org = await api("/api/org");
    clearPreviewCache();
    renderAssets();
    fillBrandKitLogoSelect($("#brandKitLogo").value);
    setStatus("URL asset registered (provider=url). Use guest/public HTTPS only.", "ok");
    refreshTemplatePreview();
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$("#assignForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const tpl = state.templates.find((t) => t.id === Number(form.template_id.value));
  const body = { department: form.department.value, template_id: Number(form.template_id.value) };
  const n = state.employees.filter((x) => x.department === body.department && x.active !== false).length;
  const confirmed = await confirmAction({
    title: `Pin ${tpl ? tpl.name : "this template"} for ${body.department}?`,
    message: `${plural(n, "licensed user")} will get an override. Assignment rules stop applying to them until the override is cleared.`,
    action: "Pin template",
  });
  if (!confirmed) return;
  try {
    const result = await jsonPost("/api/employees/assign-department", body);
    state.employees = await api("/api/employees");
    renderEmployees();
    renderRollout();
    if (state.rulesEnabled) loadRules();
    setStatus(
      `Pinned ${tpl ? tpl.name : "the template"} as an override for ${result.updated} ${result.updated === 1 ? "person" : "people"} in ${result.department}.`,
      "ok"
    );
  } catch (err) {
    setStatus(err.message, "err");
  }
});

$$(".copy-guide").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const card = btn.closest(".card");
    const text = card?.querySelector(".guide-text")?.textContent?.trim() || "";
    const title = card?.querySelector("strong")?.textContent?.trim() || "Install guide";
    try {
      await navigator.clipboard.writeText(`${title}\n${text}`);
      setStatus(`${title} instructions copied.`, "ok");
    } catch (err) {
      setStatus(`Couldn't copy: ${err.message}`, "err");
    }
  });
});

async function refreshPreview() {
  const id = $("#previewEmployee").value;
  if (!id) {
    showPreviewEmpty();
    return;
  }
  const includeLegal = $("#includeLegal").checked;
  try {
    let data;
    if (id === SAMPLE_VALUE) {
      const tpl = defaultTemplate() || state.templates[0];
      if (!tpl) {
        setStatus("Create a template before previewing the sample employee.", "err");
        return;
      }
      data = await api(`/api/templates/${tpl.id}/preview?include_legal=${includeLegal}`);
    } else {
      data = await api(`/api/employees/${id}/signature?include_legal=${includeLegal}`);
    }
    state.lastHtml = data.html; // Absolute URLs for Copy HTML button
    state.lastPlain = data.plain_text || "";
    state.previewIsSample = id === SAMPLE_VALUE;
    // Use server-provided preview_html (rewritten, scoped to PUBLIC_BASE_URL) for iframe
    $("#previewPane").replaceChildren(sandboxFrame(data.preview_html || data.html, "Signature preview", "sandbox-frame signature-frame"));
    $("#htmlSource").textContent = data.html; // Show original absolute URLs in source view
    $("#plainSource").textContent = data.plain_text || "";
    updatePreviewActions();
  } catch (err) {
    setStatus(err.message, "err");
  }
}

$("#refreshPreview").addEventListener("click", refreshPreview);
$("#includeLegal").addEventListener("change", refreshPreview);
$("#previewEmployee").addEventListener("change", () => {
  updatePreviewActions();
  refreshPreview();
});

$("#copyHtml").addEventListener("click", async () => {
  if (!state.lastHtml) {
    setStatus("Nothing to copy yet.", "err");
    return;
  }
  await navigator.clipboard.writeText(state.lastHtml);
  setStatus(state.previewIsSample ? "Sample signature HTML copied." : "Signature HTML copied.", "ok");
});

$("#bulkExport").addEventListener("click", async () => {
  if (!state.employees.length) {
    setStatus("Import licensed users before bulk export.", "err");
    return;
  }
  try {
    const data = await api("/api/export/all");
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "signops-signatures.json";
    a.click();
    URL.revokeObjectURL(url);
    setStatus(`Exported ${data.count} signatures.`, "ok");
  } catch (err) {
    setStatus(err.message, "err");
  }
});

// IT sign-in (2e). Returns true when a session is live and the console has loaded.
async function startSignIn() {
  const config = await api("/auth/config");
  if (!config.ready) {
    setStatus("IT sign-in is misconfigured on this server. Check the server log.", "err");
    return false;
  }
  const res = await rawFetch("/auth/me");
  if (res.ok) {
    const me = await res.json();
    setCsrf(me.csrf_token);
    $("#whoamiName").textContent = `${me.email} · ${me.role === "admin" ? "Admin" : "Read-only"}`;
    $("#whoami").hidden = false;
    setSessionUnlocked(true);
    await loadAll();
    if (me.role !== "admin") setStatus("You have read-only access. Ask an IT admin if you need to make changes.");
    return true;
  }
  const buttons = $("#signinButtons");
  buttons.replaceChildren();
  for (const p of config.providers) {
    const link = el("a", `Sign in with ${p.label}`, "btn primary", { href: `/auth/login/${encodeURIComponent(p.id)}` });
    buttons.append(link, " ");
  }
  $("#signinBox").hidden = false;
  setSessionUnlocked(false);
  return false;
}

async function startLocalSession() {
  const res = await rawFetch("/api/local-session");
  if (!res.ok) return false;
  const me = await res.json();
  setCsrf(me.csrf_token);
  state.localSession = true;
  state.rulesEnabled = true;
  $("#whoamiName").textContent = `${me.email} · Admin`;
  $("#whoami").hidden = false;
  setSessionUnlocked(true);
  await loadAll();
  return true;
}

$("#signOutBtn").addEventListener("click", endServerSession);
reloadWhenRestored();

async function start() {
  const health = await api("/api/health");
  state.adminRequired = health.admin_required;
  state.sso = !!health.sso_enabled;
  state.tokenConfigured = !!health.admin_token_configured;
  state.tokenAccepted = health.admin_token_accepted !== false;
  state.rulesEnabled = state.tokenConfigured || state.sso;
  state.outlookAddin = health.outlook_addin || "off";
  state.localLogin = !!health.local_login;
  if (!health.admin_required) {
    setSessionUnlocked(true);
    return loadAll();
  }
  setSessionUnlocked(false);
  const form = $("#authForm");
  $("#localLoginLink").hidden = !state.localLogin;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    state.localSession = false;
    setToken(form.token.value);
    form.token.value = "";
    try {
      await loadAll();
      form.hidden = true;
      setSessionUnlocked(true);
      setStatus(""); // session state lives in the header toggle; reserve banners for real feedback
    } catch (err) {
      setToken("");
      setSessionUnlocked(false);
      form.hidden = false;
      setStatus(err.status === 401 ? "That admin token was not accepted." : err.message, "err");
    }
  });
  // Same order as the server gate: a first-admin session wins over an IT sign-in session.
  if (state.localLogin && (await startLocalSession())) return;
  if (state.sso) {
    if (await startSignIn()) return;
    if (!state.tokenAccepted || !health.admin_token_configured) return;
  } else if (!health.admin_token_configured && !state.localLogin) {
    setStatus("SIGNOPS_ADMIN_TOKEN must be set on the server before this console can be used.", "err");
    return;
  }
  form.hidden = false;
}

start().catch((err) => setStatus(err.message, "err"));
