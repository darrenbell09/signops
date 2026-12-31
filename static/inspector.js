// Employee inspection drawer: stored details and the signature this person gets.
import { api, badge, button, el, fmt, jsonBody, sandboxFrame } from "./common.js";
import { facts } from "./ui.js";

let open = null;

export function personFacts(emp, { template, assignedBy }) {
  return [
    ["Email", emp.email], ["Title", emp.job_title], ["Department", emp.department], ["Office", emp.office],
    ["Phone", emp.phone], ["Mobile", emp.mobile], ["Signature", template], ["Assigned by", assignedBy],
    ["Assigned", emp.template_assigned_at ? fmt(emp.template_assigned_at) : ""],
  ].filter(([, v]) => v);
}

export function closeInspector() {
  if (!open) return;
  open.close();
  open.remove();
  open = null;
}

// actions: [[label, run]]; run is called after the drawer closes.
export async function inspectEmployee(emp, { name, template, assignedBy, brandKit, actions, onSaved }) {
  closeInspector();
  const dlg = el("dialog", "", "drawer", { "aria-labelledby": "inspectTitle", "data-side": "right" });
  open = dlg;
  const head = el("div", "", "drawer-head");
  head.append(el("h2", name, "", { id: "inspectTitle" }), button("×", "drawer-close", () => dlg.close(), { "aria-label": "Close" }));
  const tags = el("div", "", "flag-badges");
  tags.append(badge(emp.source), el("span", emp.active === false ? "Inactive" : "Active", emp.active === false ? "badge" : "badge ok"));
  if (emp.is_shared_mailbox) tags.append(el("span", "Shared mailbox", "badge"));
  const kit = el("label", "Brand kit", "inspect-kit");
  kit.append(brandKit);
  const preview = el("div", "", "preview-card inspect-preview");
  preview.append(el("p", "Loading signature…", "meta"));
  const foot = el("div", "", "drawer-foot");
  for (const [label, run] of actions) foot.append(button(label, "btn", () => { closeInspector(); run(); }));
  const note = el("p", "", "meta", { role: "status" });
  const body = el("div", "", "drawer-body");
  body.append(tags, facts(personFacts(emp, { template, assignedBy })), kit, note, el("h2", "Signature"), preview);
  dlg.append(head, body, foot);
  dlg.addEventListener("close", () => {
    dlg.remove();
    if (open === dlg) open = null;
  });
  const load = async () => {
    try {
      const data = await api(`/api/employees/${emp.id}/signature`);
      if (open === dlg) preview.replaceChildren(sandboxFrame(data.preview_html || data.html, `Signature for ${emp.email}`));
    } catch (err) {
      if (open === dlg) preview.replaceChildren(el("p", `Signature unavailable: ${err.message}`, "meta err-text"));
    }
  };
  brandKit.addEventListener("change", async () => {
    const brand_kit_id = brandKit.value ? Number(brandKit.value) : null;
    brandKit.disabled = true;
    try {
      Object.assign(emp, await api(`/api/employees/${emp.id}/brand-kit`, jsonBody("PUT", { brand_kit_id })));
      onSaved?.();
      note.className = "meta";
      note.textContent = "Brand kit updated.";
      await load();
    } catch (err) {
      brandKit.value = emp.brand_kit_id ? String(emp.brand_kit_id) : "";
      note.className = "meta err-text";
      note.textContent = err.message;
    } finally {
      brandKit.disabled = false;
    }
  });
  document.body.append(dlg);
  dlg.showModal();
  await load();
}
