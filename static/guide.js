// Guided setup (Easy / Advanced) over the console's existing actions. Progress lives in memory.
import { $, button, el, setStatus } from "./common.js";
import { row } from "./ui.js";
import { blockedReason, stepAfterSwitch, stepFacts, stepsFor } from "./setup-steps.js";

let ctx = null;
let generation = 0;
const G = { mode: "", step: "brand", skipped: new Set(), busy: false };

export function initGuide(context) {
  ctx = context;
}

export function clearGuide() {
  generation += 1;
  $("#panel-setup").replaceChildren();
}

export function showGuide() {
  $("#panel-setup").replaceChildren(...(G.mode ? flow() : chooser()));
}

function start(mode) {
  G.step = G.mode ? stepAfterSwitch(G.step, mode) : "brand";
  G.mode = mode;
  showGuide();
}

function chooser() {
  const options = el("div", "", "choices");
  for (const [mode, title, text, cls] of [
    ["easy", "Easy setup", "Brand, logo, licensed users, a default signature and delivery.", "btn primary"],
    ["advanced", "Advanced setup", "Everything in Easy, plus legal notice, assignment rules, internal mail and IT sign-in.", "btn"],
  ]) {
    const card = el("div", "", "card choice");
    card.append(el("h2", title), el("span", `${stepsFor(mode).length - 1} steps`, "badge"), el("p", text, "meta"),
      button(`Start ${title}`, cls, () => start(mode)));
    options.append(card);
  }
  return [el("h1", "Set up SignOps"), el("p", "Work through the essentials in order. Each step saves as you go, and you can leave at any time.", "lede"), options];
}

function goTo(id) {
  G.step = id;
  showGuide();
  $("#guideTitle")?.focus();
}

function flow() {
  const data = ctx.read();
  const steps = stepsFor(G.mode);
  const at = steps.findIndex((s) => s.id === G.step);
  const step = steps[at];
  const facts = stepFacts(step.id, data);

  const rail = el("ol", "", "rail");
  steps.forEach((s, i) => {
    const skipped = G.skipped.has(s.id);
    const done = !skipped && i < at;
    const item = button("", "rail-step", () => goTo(s.id), { "aria-current": i === at ? "step" : false });
    item.append(el("span", done ? "✓" : skipped ? "–" : String(i + 1), `rail-num${done ? " is-done" : ""}`), el("span", s.title));
    if (skipped) item.append(el("span", "Skipped", "badge"));
    const li = el("li");
    li.append(item);
    rail.append(li);
  });
  const side = el("nav", "", "guide-side", { "aria-label": "Setup steps" });
  const other = G.mode === "easy" ? "advanced" : "easy";
  side.append(rail, button(other === "advanced" ? "Switch to Advanced setup" : "Back to Easy setup", "link", () => start(other)));

  const body = el("div", "", "guide-body");
  body.append(el("p", `Step ${at + 1} of ${steps.length}`, "meta"), el("h1", step.title, "", { id: "guideTitle", tabindex: "-1" }), el("p", step.lede, "lede"));
  const next = () => {
    G.skipped.delete(step.id);
    goTo(steps[at + 1].id);
  };
  const content = el("div", "", "guide-content");
  body.append(content);

  let reason = at === 0 ? "This is the first step." : "";
  const foot = el("div", "", "guide-foot");
  const back = button("Back", "btn ghost", () => goTo(steps[at - 1].id), { disabled: at === 0 });
  const right = el("div", "", "guide-actions");
  if (step.optional && !facts.done) right.append(button("Skip for now", "btn ghost", () => { G.skipped.add(step.id); goTo(steps[at + 1].id); }));

  if (step.id === "brand") {
    content.append(brandForm(data.state.org, next));
    right.append(button("Save and continue", "btn primary", null, { type: "submit", form: "guideBrand" }));
  } else if (step.id === "finish") {
    content.append(summary(steps.slice(0, -1), data));
    right.append(button("Finish setup", "btn primary", () => {
      G.mode = "";
      G.skipped.clear();
      setStatus("Setup finished. The checklist on Overview shows anything left.", "ok");
      ctx.go("dashboard");
    }));
  } else {
    content.append(...stepContent(step.id, facts, data));
    reason = blockedReason(step, facts);
    right.append(button("Continue", "btn primary", next, { disabled: !!reason, "aria-describedby": reason ? "guideReason" : false }));
  }
  foot.append(back, right);
  body.append(foot);
  if (reason) body.append(el("p", reason, "meta guide-reason", { id: "guideReason" }));

  const wrap = el("div", "", "guide");
  wrap.append(side, body);
  return [wrap];
}

// Runs a save, then `after` unless the console was locked meanwhile.
async function attempt(work, after) {
  if (G.busy) return;
  G.busy = true;
  const mine = generation;
  try {
    await work();
    if (mine === generation) after();
  } catch (err) {
    setStatus(err.message, "err");
  } finally {
    G.busy = false;
  }
}

function brandForm(org, next) {
  const form = el("form", "", "grid-form", { id: "guideBrand" });
  const field = (label, name, attrs = {}) => {
    const wrap = el("label", label, attrs.type === "color" ? "" : "full");
    const input = el("input", "", "", { name, ...attrs });
    input.value = org[name] || "";
    wrap.append(input);
    form.append(wrap);
  };
  field("Company name", "name", { required: true });
  field("Website URL", "website_url", { type: "url", placeholder: "https://", pattern: "https://.+", maxlength: "500" });
  field("Primary color", "primary_color", { type: "color" });
  field("Accent color", "accent_color", { type: "color" });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    attempt(() => ctx.saveOrg(Object.fromEntries(new FormData(form))), next);
  });
  return form;
}

function upload(label, accept, submitLabel, send) {
  const row = el("div", "", "guide-row");
  const input = el("input", "", "", { type: "file", accept, hidden: true });
  const name = el("span", "No file chosen", "meta");
  const submit = button(submitLabel, "btn", () => attempt(async () => {
    submit.disabled = true;
    submit.textContent = "Uploading…";
    try {
      await send(input.files[0]);
    } finally {
      submit.disabled = false;
      submit.textContent = submitLabel;
    }
  }, showGuide), { disabled: true });
  input.addEventListener("change", () => {
    name.textContent = input.files[0]?.name || "No file chosen";
    submit.disabled = !input.files[0];
  });
  row.append(input, button(label, "btn", () => input.click()), name, submit);
  return row;
}

function links(...items) {
  const row = el("div", "", "guide-row");
  row.append(...items);
  return row;
}
const open = (label, route) => button(label, "btn", () => ctx.go(route));

function stepContent(id, facts, { state, channels }) {
  const status = links(el("span", facts.done ? "Ready" : "Not set", facts.done ? "badge ok" : "badge"), el("span", facts.summary));
  const out = [status];
  if (id === "logo") {
    out.push(upload("Choose image…", "image/png,image/jpeg,image/gif,image/webp", "Upload logo", ctx.uploadLogo));
  } else if (id === "people") {
    out.push(upload("Choose CSV…", ".csv,text/csv", "Import CSV", ctx.importCsv),
      links(el("a", "Download sample CSV", "link", { href: "/static/sample-employees.csv", download: true }),
        el("a", "Connect directory", "btn", { href: "/directory#connect" })));
  } else if (id === "signature") {
    const tpl = state.templates.find((t) => t.is_default);
    if (tpl) {
      const card = el("div", "", "preview-card");
      ctx.fillPreview(card, tpl.id);
      out.push(card, links(button("Edit signature", "btn", () => ctx.editTemplate(tpl.id))));
    } else out.push(links(open("Open signatures", "signatures")));
  } else if (id === "deliver") {
    const list = el("div", "", "rows");
    for (const c of channels) {
      list.append(row(c.name, c.delivers ? "" : "Legal footer only", el("span", c.label, `badge ${c.kind}`.trim())));
    }
    out.push(list, links(open("Open deploy", "rollout"), open("Export manually", "preview")));
  } else {
    const [label, route] = { legal: ["Open legal notices", "legal"], rules: ["Open assignment rules", "rules"], internal: ["Open internal mail settings", "internal"], signin: ["View sign-in", "access"] }[id];
    out.push(links(open(label, route)));
  }
  return out;
}

function summary(steps, data) {
  const list = el("div", "", "rows");
  for (const s of steps) {
    const facts = stepFacts(s.id, data);
    const r = el("div", "", "row");
    const text = el("div", "", "row-text");
    text.append(el("span", s.title), el("span", facts.summary, "meta"));
    r.append(text, el("span", facts.done ? "Ready" : G.skipped.has(s.id) ? "Skipped" : "Not set", facts.done ? "badge ok" : "badge"),
      button("Edit", "link", () => goTo(s.id), { "aria-label": `Edit ${s.title}` }));
    list.append(r);
  }
  return list;
}
