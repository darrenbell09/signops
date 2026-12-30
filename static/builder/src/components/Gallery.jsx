import React, { useState } from "react";
import { Modal } from "./Modals.jsx";
import { compileVisualHtml } from "../compile/html.js";
import { SAMPLE_EMPLOYEE } from "../model/constants.js";
import { blankDocument } from "../model/starters.js";

const BLANK = { id: "blank", name: "Blank template", doc: blankDocument() };

// Layout gallery. The blank template is always first. Replacing existing blocks asks first.
export function TemplateGalleryModal({ layouts, brandKitSummary, replaces, onPick, onClose }) {
  const [pending, setPending] = useState(null);
  const pick = (layout) => (replaces ? setPending(layout) : onPick(layout));

  if (pending) {
    return (
      <Modal
        title={`Replace current blocks with ${pending.name}?`}
        onClose={onClose}
        actions={
          <>
            <button type="button" className="sob-btn ghost" autoFocus onClick={() => setPending(null)}>
              Cancel
            </button>
            <button type="button" className="sob-btn primary" onClick={() => onPick(pending)}>
              Replace blocks
            </button>
          </>
        }
      >
        <p className="sob-meta">Nothing is stored until you save.</p>
      </Modal>
    );
  }

  return (
    <Modal
      title="Choose a layout"
      wide
      onClose={onClose}
      actions={
        <button type="button" className="sob-btn ghost" onClick={onClose}>
          Close
        </button>
      }
    >
      <div className="sob-gallery">
        {[BLANK, ...layouts].map((layout) => (
          <button key={layout.id} type="button" className="sob-gallery-card" onClick={() => pick(layout)}>
            <span className={`sob-thumb${layout === BLANK ? " is-blank" : ""}`} aria-hidden="true">
              {layout === BLANK ? (
                "+"
              ) : (
                <iframe
                  title={layout.name}
                  sandbox=""
                  tabIndex={-1}
                  srcDoc={compileVisualHtml(layout.doc, { employee: SAMPLE_EMPLOYEE, brandKitSummary })}
                />
              )}
            </span>
            <span className="sob-gallery-name">{layout.name}</span>
          </button>
        ))}
      </div>
    </Modal>
  );
}
