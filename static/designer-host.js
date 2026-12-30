// Hosts the vendored designer and the Raw HTML editor for one template.
import { api, button, el, jsonBody, setStatus } from "./common.js";
import { confirmAction } from "./confirm.js";
import {
  assetSrc, canvasBrand, canvasPerson, designKey, detachPayload, legalWarning, noticeFor, rawPayload,
  readDesign, visualPayload,
} from "./designer-model.js";
import { createPreview, personPicker } from "./designer-preview.js";

export async function loadDesigner() {
  if (window.SignOpsDesigner) return window.SignOpsDesigner;
  await new Promise((resolve, reject) => {
    const s = el("script", "", "", { src: "/static/designer/designer.js" });
    s.onload = resolve;
    s.onerror = () => reject(new Error("could not load the designer"));
    document.head.append(s);
  });
  return window.SignOpsDesigner;
}

// ctx: { tpl, gallery, read(), onSaved(tpl), upload(file), close() }
export function openDesigner(root, lib, ctx) {
  let tpl = { ...ctx.tpl };
  let handle = null;
  let preview = null;
  let dirty = false;
  let busy = false;
  let closed = false;
  let savedKey = null;
  let compact = { compact_reply_enabled: !!tpl.compact_reply_enabled, compact_include_legal: !!tpl.compact_include_legal };
  const view = { employeeId: null, audience: "external", variant: "full" };
  const people = (ctx.read().employees || []).filter((e) => e.active !== false).slice(0, 200);
  const current = () => ({ ...tpl, ...compact });
  const notice = () => noticeFor(tpl, ctx.read().legal || []);

  const warnUnload = (e) => { if (dirty) e.preventDefault(); };
  window.addEventListener("beforeunload", warnUnload);

  function teardown() {
    handle?.destroy();
    preview?.stop();
    handle = preview = null;
  }

  async function persist(payload) {
    if (busy) throw new Error("A save is already running.");
    busy = true;
    try {
      const saved = tpl.id
        ? await api(`/api/templates/${tpl.id}`, jsonBody("PATCH", payload))
        : await api("/api/templates", jsonBody("POST", payload));
      tpl = saved;
      await ctx.onSaved(saved).catch(() => {});
      return saved;
    } finally {
      busy = false;
    }
  }

  async function attempt(run) {
    try {
      await run();
    } catch (err) {
      setStatus(err.message, "err");
    }
  }

  async function saveVisual(json) {
    try {
      await persist(visualPayload(tpl, json, compact));
    } catch (err) {
      setStatus(`Design not saved: ${err.message}`, "err");
      throw err;
    }
    savedKey = designKey(json);
    dirty = !!handle && designKey(handle.save()) !== savedKey;
    setStatus("Template saved.", "ok");
  }

  async function detach() {
    const json = handle.save();
    const needsSave = !tpl.id || tpl.editor_mode !== "visual" || dirty;
    const replaces = tpl.editor_mode === "raw_html" ? " That replaces the raw HTML saved for this template." : "";
    const ok = await confirmAction({
      title: "Switch to Raw HTML?",
      message: "The server builds HTML from this design, with merge fields for each person, and saves it as a Raw HTML template. "
        + `The visual design is kept so you can restore it.${needsSave ? " Your design is saved first." : ""}${replaces}`,
      action: "Switch to Raw HTML",
    });
    if (!ok || closed) return;
    if (needsSave) await saveVisual(json);
    await persist(detachPayload(compact));
    setStatus("Switched to Raw HTML.", "ok");
    if (!closed) showRaw();
  }

  async function toVisual(restore) {
    const ok = await confirmAction({
      title: restore ? "Restore the visual design?" : "Start a new visual design?",
      message: "The raw HTML stays in use until you save the visual design. Saving then replaces it."
        + (dirty ? " Unsaved HTML edits are discarded." : ""),
      action: restore ? "Restore design" : "Choose a layout",
    });
    if (ok && !closed) showVisual(restore ? readDesign(tpl.visual_snapshot_json) : null, { unsaved: restore });
  }

  function toggle(label, key, onChange) {
    const box = el("input", "", "", { type: "checkbox" });
    box.checked = compact[key];
    box.addEventListener("change", () => {
      compact = { ...compact, [key]: box.checked };
      if (!compact.compact_reply_enabled) compact.compact_include_legal = false;
      dirty = true;
      onChange();
    });
    const wrap = el("label", "", "check");
    wrap.append(box, document.createTextNode(label));
    return wrap;
  }

  function showVisual(doc, { unsaved = false } = {}) {
    teardown();
    const bar = el("div", "", "designer-bar");
    const warning = el("p", "", "designer-warning", { role: "status", hidden: true });
    const mount = el("div");
    root.replaceChildren(bar, warning, mount);
    const update = (json) => {
      warning.textContent = legalWarning(JSON.parse(json), current(), notice());
      warning.hidden = !warning.textContent;
      if (!preview.root.hidden) preview.schedule();
    };
    preview = createPreview({ view, read: () => ({ tpl: current(), body: { editor_mode: "visual", visual_json: handle.save() } }) });
    preview.root.hidden = true;
    mount.before(preview.root);

    const state = ctx.read();
    const emp = people.find((e) => e.id === view.employeeId) || null;
    handle = lib.mountDesigner(mount, {
      document: doc || undefined,
      startInGallery: !doc,
      name: tpl.name,
      useTemplateCta: !!(tpl.cta_label && tpl.cta_url),
      person: canvasPerson(emp),
      brand: canvasBrand({ tpl, org: state.org, kits: state.brandKits || [], assets: state.assets || [], emp, notice: notice() }),
      onSave: saveVisual,
      onChange: (json) => { dirty = designKey(json) !== savedKey || dirtyCompact(); update(json); },
      onClose: () => ctx.close(),
      onUpload: async (file) => {
        try {
          return assetSrc(await ctx.upload(file));
        } catch (err) {
          setStatus(`Upload failed: ${err.message}`, "err");
          throw err;
        }
      },
      confirmReplace: () => confirmAction({
        title: "Replace this design?", message: "The chosen layout replaces the blocks in this design. You can undo this.", action: "Replace",
      }),
    });
    savedKey = unsaved ? null : designKey(handle.save());
    dirty = unsaved || dirtyCompact();
    update(handle.save());

    const changed = () => { fillBar(); update(handle.save()); };
    const fillBar = () => {
      const legal = toggle("Include legal notice in replies", "compact_include_legal", changed);
      legal.hidden = !compact.compact_reply_enabled;
      const show = button(preview.root.hidden ? "Preview sent email" : "Hide preview", "btn", () => {
        preview.root.hidden = !preview.root.hidden;
        fillBar();
        if (!preview.root.hidden) { preview.refresh(); preview.root.scrollIntoView({ block: "nearest" }); }
      });
      bar.replaceChildren(
        personPicker(people, view, () => {
          const json = handle.save();
          const edited = designKey(json) !== savedKey;
          showVisual(doc || edited ? JSON.parse(json) : null, { unsaved: edited });
        }),
        show,
        toggle("Use the Reply layout in Outlook", "compact_reply_enabled", changed),
        legal,
        button("Edit as Raw HTML", "btn ghost", () => attempt(detach)),
      );
    };
    fillBar();
  }

  function dirtyCompact() {
    return compact.compact_reply_enabled !== !!tpl.compact_reply_enabled
      || compact.compact_include_legal !== !!tpl.compact_include_legal;
  }

  function showRaw() {
    teardown();
    dirty = false;
    const area = el("textarea", "", "designer-raw", { "aria-label": "HTML body", spellcheck: "false", rows: 18 });
    area.value = tpl.html_body || "";
    preview = createPreview({
      view, read: () => ({ tpl: current(), body: { editor_mode: "raw_html", html_body: area.value, compact_html: tpl.compact_html || null } }),
    });
    area.addEventListener("input", () => { dirty = area.value !== (tpl.html_body || ""); preview.schedule(); });
    const bar = el("div", "", "designer-bar");
    bar.append(el("strong", `${tpl.name} · Raw HTML`), personPicker(people, view, () => preview.refresh()));
    if (tpl.visual_snapshot_json) bar.append(button("Restore visual design", "btn", () => attempt(() => toVisual(true))));
    bar.append(
      button("Start new visual design", "btn ghost", () => attempt(() => toVisual(false))),
      button("Save HTML", "btn primary", () => attempt(async () => {
        const sent = area.value;
        await persist(rawPayload(tpl, sent));
        if (area.value === sent) { area.value = tpl.html_body || ""; dirty = false; }
        setStatus("Template saved.", "ok");
      })),
    );
    const note = "Use table-based HTML. The server removes scripts and unsafe markup when you save."
      + (tpl.compact_html ? " Replies keep using the stored reply HTML." : "");
    const grid = el("div", "", "designer-raw-grid");
    grid.append(area, preview.root);
    root.replaceChildren(bar, el("p", note, "meta"), grid);
    preview.refresh();
  }

  if (tpl.editor_mode === "raw_html") showRaw();
  else showVisual(ctx.gallery ? null : readDesign(tpl.visual_json));

  return {
    get id() { return tpl.id || null; },
    get dirty() { return dirty; },
    close() {
      closed = true;
      window.removeEventListener("beforeunload", warnUnload);
      teardown();
      root.replaceChildren();
    },
  };
}
