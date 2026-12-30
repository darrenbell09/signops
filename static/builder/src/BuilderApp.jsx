import React, { useCallback, useEffect, useState } from "react";
import { TopBar } from "./components/TopBar.jsx";
import { LeftRail } from "./components/LeftRail.jsx";
import { CenterPreview } from "./components/CenterPreview.jsx";
import { RightInspector } from "./components/RightInspector.jsx";
import { RawHtmlPane } from "./components/RawHtmlPane.jsx";
import { RawToVisualModal, VisualToRawModal } from "./components/Modals.jsx";
import { TemplateGalleryModal } from "./components/Gallery.jsx";
import { needsVisualSave, restorableJson, savePayload } from "./model/payload.js";
import { addBlock, cloneDoc, defaultDocument, deleteBlock, updateBlock } from "./model/document.js";
import { STARTER_LAYOUTS, hasLegalBlock, withTemplateCta } from "./model/starters.js";
import { validateVisualJson } from "./model/validate.js";

export function BuilderApp({ opts }) {
  const tpl = opts.template || {};
  const [saved, setSaved] = useState(tpl);
  const [name, setName] = useState(tpl.name || "New template");
  const [editorMode, setEditorMode] = useState(tpl.editor_mode || "visual");
  const [doc, setDoc] = useState(() => parseVisualJson(tpl.visual_json) || defaultDocument());
  const [rawHtml, setRawHtml] = useState(tpl.html_body || "");
  const [selectedBlockId, setSelectedBlockId] = useState(null);
  const [employeeId, setEmployeeId] = useState(null);
  const [audience, setAudience] = useState("external");
  const [messageKind, setMessageKind] = useState("new");
  const [narrow, setNarrow] = useState(false);
  const [saving, setSaving] = useState(false);
  const [modal, setModal] = useState(null);
  const [showGallery, setShowGallery] = useState(Boolean(opts.startWithGallery));
  const [edited, setEdited] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [deliverabilityWarnings, setDeliverabilityWarnings] = useState([]);

  const selectedBlock = selectedBlockId ? doc.blocks[selectedBlockId] : null;

  const snapshot = JSON.stringify([name, editorMode, doc, rawHtml]);
  const [baseline, setBaseline] = useState(snapshot);
  const dirty = snapshot !== baseline;
  useEffect(() => {
    opts.onDirtyChange?.(dirty);
    if (!dirty) return undefined;
    const warn = (e) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [opts, dirty]);

  const fromRaw = editorMode === "raw_html" || (editorMode === "classic" && saved.editor_mode === "raw_html");
  const openLayouts = () => (fromRaw ? setModal({ type: "r2v" }) : setShowGallery(true));

  const fetchDeliverability = useCallback(
    async (ctx) => {
      if (!opts.fetchPreview) {
        setDeliverabilityWarnings([]);
        return;
      }
      try {
        const data = await opts.fetchPreview({
          name,
          editor_mode: ctx.editorMode,
          visual_json: ctx.editorMode === "visual" ? JSON.stringify(ctx.doc) : null,
          html_body: ctx.editorMode === "raw_html" ? ctx.rawHtml : null,
          employee_id: ctx.employeeId ? Number(ctx.employeeId) : null,
          audience: ctx.audience,
          compose: ctx.messageKind === "reply" ? "reply" : "new",
          variant: ctx.messageKind === "reply" ? "compact" : "full",
          include_legal: true,
          compact_reply_enabled: Boolean(tpl.compact_reply_enabled),
        });
        setDeliverabilityWarnings(data?.deliverability_warnings || []);
      } catch {
        setDeliverabilityWarnings([]);
      }
    },
    [opts, name]
  );

  const applyMode = useCallback(
    (mode, meta = {}) => {
      setEditorMode(mode);
      opts.onModeChange?.(mode, meta);
    },
    [opts]
  );

  const handleModeClick = (mode) => {
    if (mode === editorMode) return;
    if (mode === "raw_html" && editorMode === "visual") {
      setModal({ type: "v2r" });
      return;
    }
    if (mode === "visual" && fromRaw) {
      setModal({ type: "r2v" });
      return;
    }
    applyMode(mode);
  };

  // Stores the design and returns the saved template, or null after showing the error.
  const persist = async (mode) => {
    setSaveError("");
    if (mode === "visual") {
      const v = validateVisualJson(doc);
      if (!v.ok) {
        setSaveError(`Template JSON invalid: ${v.error}`);
        return null;
      }
    }
    setSaving(true);
    try {
      const result = await opts.onSave?.(savePayload(saved, { name, editorMode: mode, doc, rawHtml }));
      if (result) setSaved(result);
      setBaseline(snapshot);
      return result || null;
    } catch (err) {
      setSaveError(err.message || "Couldn't save this template.");
      return null;
    } finally {
      setSaving(false);
    }
  };

  const detach = async () => {
    setModal(null);
    const source = needsVisualSave(saved, doc) ? await persist("visual") : saved;
    if (!source?.html_body) return;
    setRawHtml(source.html_body);
    applyMode("raw_html", { from: "visual" });
  };

  const restorable = parseVisualJson(restorableJson(saved));

  const onInsertMerge = (blockId, token) => {
    const block = doc.blocks[blockId];
    if (!block || block.type !== "cta") return;
    const field = window.prompt("Append merge token?", token);
    if (!field) return;
    const p = block.props || {};
    const target = window.prompt("Apply to label or url?", "label");
    if (target === "url") setDoc(updateBlock(doc, blockId, { props: { ...p, url: (p.url || "") + field } }));
    else setDoc(updateBlock(doc, blockId, { props: { ...p, label: (p.label || "") + field } }));
  };

  return (
    <div className="sob-shell">
      <TopBar
        name={name}
        editorMode={editorMode}
        onNameChange={setName}
        onModeClick={handleModeClick}
        onTemplates={opts.onNavigateTemplates}
        onLayouts={openLayouts}
        onSave={() => persist(editorMode)}
        saving={saving}
      />
      {saveError ? <p className="sob-error" role="alert">{saveError}</p> : null}
      {editorMode === "visual" && opts.brandKitSummary?.has_legal && !hasLegalBlock(doc) ? (
        <p className="sob-warning" role="status">This design has no Legal notice block, so the active legal notice won't be included.</p>
      ) : null}
      {editorMode === "classic" ? (
        <div className="sob-classic-placeholder">
          <h2>This signature uses the Classic layout</h2>
          <p className="sob-meta">Choose a layout to design it with blocks. Nothing changes until you save.</p>
          <div className="sob-modal-actions">
            {opts.onOpenClassic ? (
              <button type="button" className="sob-btn ghost" onClick={opts.onOpenClassic}>
                Open Classic settings
              </button>
            ) : null}
            <button type="button" className="sob-btn primary" onClick={openLayouts}>
              Choose a layout
            </button>
          </div>
        </div>
      ) : null}
      {editorMode === "visual" ? (
        <div className="sob-panes">
          <LeftRail
            brandKitSummary={opts.brandKitSummary}
            selectedBlockId={selectedBlockId}
            onAddBlock={(type) => { setEdited(true); const next = addBlock(doc, type); setDoc(type === "cta" ? withTemplateCta(next, tpl, [next.root.at(-1)]) : next); }}
            onSelectBlock={setSelectedBlockId}
            rootIds={doc.root}
            blocks={doc.blocks}
          />
          <CenterPreview
            doc={doc}
            brandKitSummary={opts.brandKitSummary}
            employees={opts.employees}
            employeeId={employeeId}
            onEmployeeChange={setEmployeeId}
            audience={audience}
            onAudienceChange={setAudience}
            messageKind={messageKind}
            onMessageKindChange={setMessageKind}
            narrow={narrow}
            onNarrowChange={setNarrow}
            rawHtml={rawHtml}
            editorMode={editorMode}
            deliverabilityWarnings={deliverabilityWarnings}
            onFetchDeliverability={fetchDeliverability}
          />
          <RightInspector
            block={selectedBlock}
            blockId={selectedBlockId}
            onChange={(id, patch) => { setEdited(true); setDoc(updateBlock(doc, id, patch)); }}
            onDelete={(id) => {
              setDoc(deleteBlock(doc, id));
              if (selectedBlockId === id) setSelectedBlockId(null);
            }}
            onInsertMerge={onInsertMerge}
          />
        </div>
      ) : null}
      {editorMode === "raw_html" ? (
        <>
          <RawHtmlPane html={rawHtml} onChange={setRawHtml} />
          <CenterPreview
            doc={doc}
            brandKitSummary={opts.brandKitSummary}
            employees={opts.employees}
            employeeId={employeeId}
            onEmployeeChange={setEmployeeId}
            audience={audience}
            onAudienceChange={setAudience}
            messageKind={messageKind}
            onMessageKindChange={setMessageKind}
            narrow={narrow}
            onNarrowChange={setNarrow}
            rawHtml={rawHtml}
            editorMode={editorMode}
            deliverabilityWarnings={deliverabilityWarnings}
            onFetchDeliverability={fetchDeliverability}
          />
        </>
      ) : null}
      {modal?.type === "v2r" ? (
        <VisualToRawModal
          saves={needsVisualSave(saved, doc)}
          replacesRaw={saved.editor_mode === "raw_html"}
          onCancel={() => setModal(null)}
          onConfirm={detach}
        />
      ) : null}
      {modal?.type === "r2v" ? (
        <RawToVisualModal
          canRestore={!!restorable}
          onStay={() => setModal(null)}
          onFresh={() => {
            setModal(null);
            setShowGallery(true);
          }}
          onRestore={() => {
            setDoc(restorable);
            setModal(null);
            applyMode("visual", { from: "raw_html", restored: true });
          }}
        />
      ) : null}
      {showGallery ? (
        <TemplateGalleryModal
          layouts={STARTER_LAYOUTS.map((l) => ({ ...l, doc: withTemplateCta(l.doc, tpl) }))}
          brandKitSummary={opts.brandKitSummary}
          replaces={editorMode === "visual" && doc.root.length > 0 && (!opts.startWithGallery || edited)}
          onClose={() => setShowGallery(false)}
          onPick={(layout) => {
            setDoc(cloneDoc(layout.doc));
            setSelectedBlockId(null);
            setEdited(true);
            setShowGallery(false);
            applyMode("visual");
          }}
        />
      ) : null}
    </div>
  );
}

function parseVisualJson(value) {
  if (!value) return null;
  if (typeof value === "object") return value;
  try {
    return JSON.parse(value);
  } catch {
    return null;
  }
}