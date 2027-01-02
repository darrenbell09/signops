// Signatures list: one card per template with a sandboxed preview.
import { $, $$, button, el, plural, setStatus } from "./common.js";
import { blankSchema2 } from "./designer-model.js";
import { allRules } from "./overview.js";
import { moveIndicator } from "./shell.js";
import { facts, pageHead } from "./ui.js";

const MODES = { classic: "Classic", visual: "Visual", raw_html: "Raw HTML" };
const FILTERS = [["all", "All"], ["used", "In use"], ["unused", "Unused"]];
const COPIED = ["layout", "show_photo", "show_logo", "cta_label", "cta_url", "social_linkedin", "social_x",
  "social_website", "locked", "legal_notice_id", "compact_reply_enabled", "compact_include_legal",
  "brand_kit_id", "editor_mode"];

let ctx = null;
let generation = 0;
const view = { q: "", filter: "all" };

export function modeLabel(tpl) {
  return MODES[tpl.editor_mode] || MODES.classic;
}

export function blankDocument() {
  return JSON.stringify(blankSchema2());
}

// Usage per template, default first.
export function signatureRows({ state, rules }) {
  const fallback = state.templates.find((t) => t.is_default)?.id;
  const users = new Map();
  for (const e of state.employees) {
    if (e.active === false) continue;
    const id = e.template_id ?? fallback;
    users.set(id, (users.get(id) || 0) + 1);
  }
  return state.templates
    .map((tpl) => {
      const count = users.get(tpl.id) || 0;
      const targeting = allRules(rules).filter((r) => r.template_id === tpl.id);
      const kit = state.brandKits.find((k) => k.id === tpl.brand_kit_id);
      return { tpl, users: count, rules: targeting, kit: kit ? kit.name : "Organization brand",
        used: !!tpl.is_default || count > 0 || targeting.length > 0 };
    })
    .sort((a, b) => Number(!!b.tpl.is_default) - Number(!!a.tpl.is_default));
}

export function filterRows(rows, { q = "", filter = "all" } = {}) {
  const needle = q.trim().toLowerCase();
  return rows.filter((r) => (!needle || r.tpl.name.toLowerCase().includes(needle))
    && (filter === "all" || r.used === (filter === "used")));
}

// Body for POST /api/templates. A copy is never the org default.
export function duplicateBody(tpl) {
  const body = { name: `${tpl.name.slice(0, 193)} (copy)`, is_default: false };
  for (const k of COPIED) if (tpl[k] !== undefined) body[k] = tpl[k];
  if (tpl.editor_mode === "visual") body.visual_json = tpl.visual_json;
  if (tpl.editor_mode === "raw_html") body.html_body = tpl.html_body;
  if (tpl.compact_html && tpl.editor_mode === "raw_html") body.compact_html = tpl.compact_html;
  return body;
}

// A detached template keeps a server-owned snapshot, so its copy is created visual and then detached.
export function duplicateSteps(tpl) {
  const { html_body, compact_html, ...rest } = duplicateBody(tpl);
  if (tpl.editor_mode !== "raw_html") return [rest];
  if (!tpl.visual_snapshot_json) return [duplicateBody(tpl)];
  return [{ ...rest, editor_mode: "visual", visual_json: tpl.visual_snapshot_json },
    { editor_mode: "raw_html", html_body, compact_html: compact_html ?? null, confirm_detach: true }];
}

export function initSignatures(context) {
  ctx = context;
  const closeMenus = (except) => $$("details.menu[open]").forEach((d) => { if (d !== except) d.open = false; });
  document.addEventListener("click", (e) => closeMenus(e.target.closest?.("details.menu")));
  document.addEventListener("keydown", (e) => {
    const open = $("details.menu[open]");
    if (e.key !== "Escape" || !open) return;
    open.open = false;
    $("summary", open).focus();
  });
}

export function clearSignatures() {
  generation += 1;
  $("#panel-signatures").replaceChildren();
}

export function showSignatures() {
  const rows = signatureRows(ctx.read());

  const head = pageHead("Signatures", "Company designs. Assignment rules decide who gets which one. Sample photos are from Pexels, and sample logos are Logoipsum marks. Credits are in the designer credits file.",
    button("New signature", "btn primary", () => ctx.create(false)));
  const root = $("#panel-signatures");
  if (!rows.length) {
    const empty = el("div", "", "empty-panel");
    empty.append(el("p", "No signatures yet. A new signature starts from the portrait and campaign design.", "empty"),
      button("New signature", "btn primary", () => ctx.create(false)));
    root.replaceChildren(head, empty);
    return;
  }

  const list = el("div", "", "sig-list");
  const draw = () => {
    const shown = filterRows(rows, view);
    list.replaceChildren(...(shown.length ? shown.map(card) : [el("p", "No signatures match these filters.", "empty")]));
  };
  const bar = el("div", "", "toolbar", { role: "search" });
  const tabs = el("div", "", "subnav", { role: "group", "aria-label": "Filter signatures" });
  for (const [id, label] of FILTERS) {
    const tab = button(label, `subtab${view.filter === id ? " active" : ""}`, () => {
      view.filter = id;
      for (const t of $$(".subtab", tabs)) {
        t.classList.toggle("active", t === tab);
        t.setAttribute("aria-pressed", String(t === tab));
      }
      moveIndicator(tabs);
      draw();
    }, { "aria-pressed": String(view.filter === id) });
    tabs.append(tab);
  }
  const search = el("input", "", "", { type: "search", placeholder: "Search signatures", "aria-label": "Search signatures" });
  search.value = view.q;
  search.addEventListener("input", () => { view.q = search.value; draw(); });
  bar.append(tabs, search);
  root.replaceChildren(head, bar, list);
  moveIndicator(tabs);
  draw();
}

function card({ tpl, users, rules, kit, used }) {
  const art = el("article", "", "card sig-card");
  const preview = el("div", "", "preview-card sig-preview");
  ctx.fillPreview(preview, tpl.id);

  const title = el("div", "", "sig-title");
  title.append(el("h2", tpl.name));
  if (tpl.is_default) title.append(el("span", "Org default", "badge ok"));
  else if (!used) title.append(el("span", "Unused", "badge"));

  const actions = el("div", "", "head-actions");
  actions.append(
    button("Edit signature", "btn primary", () => ctx.design(tpl.id), { "aria-label": `Edit signature ${tpl.name}` }),
    button("Edit rules", "btn", () => ctx.go("rules")),
    menu(tpl),
  );
  const top = el("div", "", "sig-top");
  top.append(title, actions);

  const targeted = rules.map((r) => r.label || r.group_external_id).join(", ");
  const info = facts([
    ["Assigned to", plural(users, "licensed user")],
    ["Rules", targeted || (tpl.is_default ? "Everyone no rule matches" : "None")],
    ["Brand kit", kit],
    ["Editor", `${modeLabel(tpl)}${tpl.compact_reply_enabled ? " · compact replies" : ""}`],
  ]);

  const body = el("div", "", "sig-body");
  body.append(top, info);
  art.append(preview, body);
  return art;
}

function menu(tpl) {
  const box = el("details", "", "menu");
  const items = el("div", "", "menu-list");
  const item = (label, run) => items.append(button(label, "menu-item", () => { box.open = false; run(); }));
  item("Classic settings", () => ctx.edit(tpl.id));
  item("View licensed users", () => ctx.users(tpl.id));
  item("Duplicate", () => duplicate(tpl));
  box.append(el("summary", "More", "btn ghost", { "aria-label": `More actions for ${tpl.name}` }), items);
  return box;
}

let copying = false;
async function duplicate(tpl) {
  if (copying) return;
  copying = true;
  const mine = generation;
  try {
    const saved = await ctx.duplicate(duplicateSteps(tpl));
    if (mine !== generation) return;
    setStatus(`Created ${saved.name}. Nobody is assigned to it yet.`, "ok");
    showSignatures();
  } catch (err) {
    setStatus(err.message, "err");
  } finally {
    copying = false;
  }
}
