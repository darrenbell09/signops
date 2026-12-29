import React from "react";

const MODES = [
  { id: "classic", label: "Classic" },
  { id: "visual", label: "Visual" },
  { id: "raw_html", label: "Raw HTML" },
];

export function TopBar({
  name,
  editorMode,
  onNameChange,
  onModeClick,
  onTemplates,
  onLayouts,
  onSave,
  saving,
}) {
  return (
    <header className="sob-top">
      <label className="sob-name-field">
        <span className="sob-sr-only">Template name</span>
        <input
          className="sob-name-input"
          value={name}
          onChange={(e) => onNameChange(e.target.value)}
          placeholder="Template name"
        />
      </label>
      <div className="sob-mode-tabs" role="tablist" aria-label="Editor mode">
        {MODES.map((m) => (
          <button
            key={m.id}
            type="button"
            role="tab"
            aria-selected={editorMode === m.id}
            className={`sob-tab${editorMode === m.id ? " is-active" : ""}`}
            onClick={() => onModeClick(m.id)}
          >
            {m.label}
          </button>
        ))}
      </div>
      <div className="sob-top-actions">
        <button type="button" className="sob-btn ghost" onClick={onLayouts}>
          Layouts
        </button>
        {onTemplates ? (
          <button type="button" className="sob-btn ghost" onClick={onTemplates}>
            Close
          </button>
        ) : null}
        <button type="button" className="sob-btn primary" onClick={onSave} disabled={saving}>
          {saving ? "Saving…" : "Save"}
        </button>
      </div>
    </header>
  );
}