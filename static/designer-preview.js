// Server-rendered preview of the design being edited, shown in a sandboxed frame.
import { api, el, jsonBody, option, sandboxFrame } from "./common.js";
import { previewPayload } from "./designer-model.js";

function picker(label, choices, value, onChange) {
  const select = el("select", "", "", { "aria-label": label });
  select.append(...choices.map(([v, text]) => option(v, text, v === value)));
  select.addEventListener("change", () => onChange(select.value));
  return select;
}

export function createPreview({ view, read }) {
  const root = el("section", "", "designer-preview", { "aria-label": "Preview of sent email" });
  const out = el("div", "", "designer-preview-out");
  let seq = 0;
  let timer = null;
  const set = (key) => (value) => { view[key] = value; refresh(); };
  const bar = el("div", "", "designer-bar");
  bar.append(
    el("strong", "Sent email preview"),
    picker("Message type", [["full", "New message"], ["compact", "Reply"]], view.variant, set("variant")),
    picker("Recipients", [["external", "External recipients"], ["internal", "Internal recipients"]], view.audience, set("audience")),
  );
  root.append(bar, out);

  async function refresh() {
    clearTimeout(timer);
    const mine = ++seq;
    const { tpl, body } = read();
    try {
      const data = await api("/api/templates/preview", jsonBody("POST", previewPayload(tpl, body, view)));
      if (mine !== seq) return;
      const warnings = (data.deliverability_warnings || []).map((w) => el("li", w.message));
      const list = el("ul", "", "deliverability-list meta");
      list.append(...warnings);
      out.replaceChildren(sandboxFrame(data.preview_html || data.html, "Sent email preview", "sandbox-frame"));
      if (warnings.length) out.append(el("p", "Deliverability advice", "meta"), list);
      if (data.missing_fields?.length) out.append(el("p", `Empty for this person: ${data.missing_fields.join(", ")}`, "meta"));
    } catch (err) {
      if (mine === seq) out.replaceChildren(el("p", `Preview unavailable: ${err.message}`, "meta err-text"));
    }
  }

  return {
    root,
    refresh,
    schedule() { clearTimeout(timer); timer = setTimeout(refresh, 400); },
    stop() { clearTimeout(timer); seq += 1; },
  };
}

export function personPicker(people, view, onChange) {
  const choices = [["", "Sample person (Alex Sample)"],
    ...people.map((e) => [String(e.id), [e.first_name, e.last_name].filter(Boolean).join(" ") || e.email])];
  return picker("Preview as", choices, String(view.employeeId || ""), (v) => {
    view.employeeId = Number(v) || null;
    onChange();
  });
}
