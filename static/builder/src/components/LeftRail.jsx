import React from "react";
import { PALETTE, blockLabel } from "../model/constants.js";

export function LeftRail({ brandKitSummary, selectedBlockId, onAddBlock, onSelectBlock, rootIds, blocks }) {
  return (
    <aside className="sob-left" aria-label="Blocks and brand kit">
      <h2 className="sob-rail-title">Blocks</h2>
      <p className="sob-meta">Click to add a block at the end.</p>
      <ul className="sob-palette">
        {PALETTE.map((item) => (
          <li key={item.type}>
            <button type="button" className="sob-palette-btn" title={item.hint} onClick={() => onAddBlock(item.type)}>
              <span className="sob-palette-label">{item.label}</span>
            </button>
          </li>
        ))}
      </ul>
      <h2 className="sob-rail-title">Structure</h2>
      {rootIds.length ? null : <p className="sob-meta">No blocks yet.</p>}
      <ol className="sob-block-list">
        {rootIds.map((id) => {
          const b = blocks[id];
          if (!b) return null;
          return (
            <li key={id}>
              <button
                type="button"
                className={`sob-block-chip${selectedBlockId === id ? " is-active" : ""}`}
                onClick={() => onSelectBlock(id)}
              >
                {blockLabel(b.type)}
                {b.external_only ? <span className="sob-badge">Ext</span> : null}
              </button>
            </li>
          );
        })}
      </ol>
      <section className="sob-brand-kit">
        <h2 className="sob-rail-title">Brand kit</h2>
        <p className="sob-brand-name">{brandKitSummary?.name || "Default kit"}</p>
        <div className="sob-swatches">
          <span
            className="sob-swatch"
            title="Primary"
            style={{ background: brandKitSummary?.primary_color || "#0F766E" }}
          />
          <span
            className="sob-swatch"
            title="Accent"
            style={{ background: brandKitSummary?.accent_color || "#115E59" }}
          />
        </div>
      </section>
    </aside>
  );
}