import React, { useState } from "react";
import { MERGE_BRAND, MERGE_EMPLOYEE, SOCIAL_PLATFORMS, blockLabel } from "../model/constants.js";

export function RightInspector({ block, blockId, onChange, onDelete, onInsertMerge }) {
  const [mergeOpen, setMergeOpen] = useState(false);
  if (!block) {
    return (
      <aside className="sob-right" aria-label="Block inspector">
        <p className="sob-meta">Select a block to edit its properties.</p>
      </aside>
    );
  }

  return (
    <aside className="sob-right" aria-label="Block inspector">
      <h2 className="sob-rail-title">{blockLabel(block.type)}</h2>
      <label className="sob-check">
        <input
          type="checkbox"
          checked={!!block.external_only}
          onChange={(e) => onChange(blockId, { external_only: e.target.checked })}
        />
        External mail only
      </label>
      {renderProps(block, blockId, onChange)}
      <div className="sob-merge-row">
        <button type="button" className="sob-btn ghost" onClick={() => setMergeOpen((v) => !v)}>
          Insert field
        </button>
        {mergeOpen ? (
          <MergeMenu
            onPick={(token) => {
              onInsertMerge(blockId, token);
              setMergeOpen(false);
            }}
          />
        ) : null}
      </div>
      <p className="sob-meta">Type {"{{"} in text fields to insert merge chips.</p>
      <button type="button" className="sob-btn ghost sob-danger-text" onClick={() => onDelete(blockId)}>
        Remove block
      </button>
    </aside>
  );
}

function renderProps(block, blockId, onChange) {
  const p = block.props || {};
  switch (block.type) {
    case "contact":
      return (
        <fieldset className="sob-fieldset">
          <legend>Contact fields</legend>
          {["email", "phone", "mobile", "department"].map((f) => (
            <label key={f} className="sob-check">
              <input
                type="checkbox"
                checked={(p.fields || []).includes(f)}
                onChange={(e) => {
                  const set = new Set(p.fields || []);
                  if (e.target.checked) set.add(f);
                  else set.delete(f);
                  onChange(blockId, { props: { ...p, fields: [...set] } });
                }}
              />
              <img className="sob-social-icon" src={`/static/builder/social/${f}.png`} width="18" height="18" alt="" />
              {label}
            </label>
          ))}
        </fieldset>
      );
    case "social":
      return (
        <fieldset className="sob-fieldset">
          <legend>Social icons</legend>
          {Object.entries(SOCIAL_PLATFORMS).map(([f, label]) => (
            <label key={f} className="sob-check">
              <input
                type="checkbox"
                checked={!!p[f]}
                onChange={(e) => onChange(blockId, { props: { ...p, [f]: e.target.checked } })}
              />
              {f}
            </label>
          ))}
        </fieldset>
      );
    case "cta":
      return (
        <>
          <label className="sob-field">
            Label
            <input
              value={p.label || ""}
              onChange={(e) => onChange(blockId, { props: { ...p, label: e.target.value } })}
            />
          </label>
          <label className="sob-field">
            URL
            <input
              value={p.url || ""}
              onChange={(e) => onChange(blockId, { props: { ...p, url: e.target.value } })}
            />
          </label>
        </>
      );
    case "divider_legal":
      return (
        <>
          <label className="sob-check">
            <input
              type="checkbox"
              checked={p.show_divider !== false}
              onChange={(e) => onChange(blockId, { props: { ...p, show_divider: e.target.checked } })}
            />
            Show divider line
          </label>
          <label className="sob-check">
            <input
              type="checkbox"
              checked={!!p.external_only_legal}
              onChange={(e) => onChange(blockId, { props: { ...p, external_only_legal: e.target.checked } })}
            />
            Legal text (compliance block)
          </label>
        </>
      );
  case "logo":
      return (
        <label className="sob-field">
          Max width (px)
          <input
            type="number"
            min={80}
            max={240}
            value={p.max_width || 180}
            onChange={(e) => onChange(blockId, { props: { ...p, max_width: Number(e.target.value) } })}
          />
        </label>
      );
    default:
      return <p className="sob-meta">No extra properties for this block.</p>;
  }
}

function MergeMenu({ onPick }) {
  return (
    <div className="sob-merge-menu" role="menu">
      <p className="sob-meta">Employee</p>
      {MERGE_EMPLOYEE.map((m) => (
        <button key={m.key} type="button" role="menuitem" onClick={() => onPick(`{{${m.key}}}`)}>
          {m.label}
        </button>
      ))}
      <p className="sob-meta">Brand / template</p>
      {MERGE_BRAND.map((m) => (
        <button key={m.key} type="button" role="menuitem" onClick={() => onPick(`{{${m.key}}}`)}>
          {m.label}
        </button>
      ))}
    </div>
  );
}