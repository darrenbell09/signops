import React, { useCallback, useMemo, useState } from "react";
import { TopBar } from "./components/TopBar.jsx";
import { LeftRail } from "./components/LeftRail.jsx";
import { CenterPreview } from "./components/CenterPreview.jsx";
import { RightInspector } from "./components/RightInspector.jsx";
import { RawHtmlPane } from "./components/RawHtmlPane.jsx";
import { RawToVisualModal, VisualToRawModal } from "./components/Modals.jsx";
import { TemplateGalleryModal } from "./components/Gallery.jsx";
import { compileVisualHtmlBody } from "./compile/html.js";
import { addBlock, cloneDoc, defaultDocument, deleteBlock, updateBlock } from "./model/document.js";
import { STARTER_LAYOUTS } from "./model/starters.js";
import { validateVisualJson } from "./model/validate.js";

export function BuilderApp({ opts }) {
  const tpl = opts.template || {};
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
  // Set when the Visual → Raw HTML confirm modal succeeds; required by the API.
  const [confirmDetach, setConfirmDetach] = useState(false);

  const selectedBlock = selectedBlockId ? doc.blocks[selectedBlockId] : null;

  const compiledHtml = useMemo(
    () => compileVisualHtmlBody(doc, { employee: null, brandKitSummary: opts.brandKitSummary, audience, messageKind, narrow }),
    [doc, opts.brandKitSummary, audience, messageKind, narrow]
  );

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
    [opts, name, compiledHtml]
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
      setModal({ type: "v2r", html: compiledHtml });
      return;
    }
    if (mode === "visual" && editorMode === "raw_html") {
      setModal({ type: "r2v" });
      return;
    }
    applyMode(mode);
  };

  const handleSave = async () => {
    setSaveError("");
    if (editorMode === "visual") {
      const v = validateVisualJson(doc);
      if (!v.ok) {
        setSaveError(`Template JSON invalid: ${v.error}`);
        return;
      }
    }
    setSaving(true);
    try {
      const payload = {
        name,
        editor_mode: editorMode,
        visual_json: editorMode === "visual" ? JSON.stringify(doc) : tpl.visual_json,
        // The server compiles visual documents itself.
        html_body: editorMode === "raw_html" ? rawHtml : null,
        compact_html: tpl.compact_html ?? null,
        confirm_detach:
          confirmDetach ||
          (editorMode === "raw_html" && (tpl.editor_mode || "classic") === "visual"),
      };
      await opts.onSave?.(payload);
    } catch (err) {
      setSaveError(err.message || "Couldn't save this template.");
    } finally {
      setSaving(false);
    }
  };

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
        onLayouts={() => setShowGallery(true)}
        onSave={handleSave}
        saving={saving}
      />
      {saveError ? <p className="sob-error" role="alert">{saveError}</p> : null}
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
            <button type="button" className="sob-btn primary" onClick={() => setShowGallery(true)}>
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
            onAddBlock={(type) => { setEdited(true); setDoc(addBlock(doc, type)); }}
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
          compiledHtml={modal.html}
          onCancel={() => setModal(null)}
          onConfirm={() => {
            setRawHtml(modal.html);
            setConfirmDetach(true);
            setModal(null);
            applyMode("raw_html", { from: "visual", visual_snapshot_json: doc });
          }}
        />
      ) : null}
      {modal?.type === "r2v" ? (
        <RawToVisualModal
          onStay={() => setModal(null)}
          onFresh={() => {
            setModal(null);
            setShowGallery(true);
          }}
          onRestore={() => {
            const snap = parseVisualJson(tpl.visual_snapshot_json) || parseVisualJson(tpl.visual_json);
            if (snap) setDoc(snap);
            setModal(null);
            applyMode("visual", { from: "raw_html", restored: true });
          }}
        />
      ) : null}
      {showGallery ? (
        <TemplateGalleryModal
          layouts={STARTER_LAYOUTS}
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