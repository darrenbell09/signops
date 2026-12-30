// What the designer sends to the API. The server compiles visual documents, so no client HTML
// (which holds sample data) is ever sent for them.
export function savePayload(saved, { name, editorMode, doc, rawHtml }) {
  const was = saved.editor_mode || "classic";
  if (editorMode === "visual") {
    return { name, editor_mode: "visual", visual_json: JSON.stringify(doc), html_body: null, compact_html: null };
  }
  if (editorMode === "raw_html") {
    return { name, editor_mode: "raw_html", html_body: rawHtml, confirm_detach: was === "visual" };
  }
  return { name, editor_mode: "classic" };
}

// Detaching needs the stored, server-compiled body of exactly this document.
export function needsVisualSave(saved, doc) {
  return !saved.id || saved.editor_mode !== "visual" || !saved.html_body
    || JSON.stringify(typeof saved.visual_json === "string" ? JSON.parse(saved.visual_json) : saved.visual_json) !== JSON.stringify(doc);
}

// While a saved visual template is being detached, its current design is the one to restore.
export function restorableJson(saved) {
  return (saved.editor_mode === "visual" ? saved.visual_json : saved.visual_snapshot_json) || null;
}
