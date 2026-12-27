import React from "react";

export function Modal({ title, children, actions, onClose }) {
  return (
    <div className="sob-modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="sob-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="sob-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <h3 id="sob-modal-title">{title}</h3>
        <div className="sob-modal-body">{children}</div>
        <div className="sob-modal-actions">{actions}</div>
      </div>
    </div>
  );
}

export function VisualToRawModal({ compiledHtml, onConfirm, onCancel }) {
  return (
    <Modal
      title="Switch to Raw HTML?"
      onClose={onCancel}
      actions={
        <>
          <button type="button" className="sob-btn ghost" onClick={onCancel}>
            Cancel
          </button>
          <button type="button" className="sob-btn primary" onClick={onConfirm}>
            Edit HTML
          </button>
        </>
      }
    >
      <p className="sob-meta">
        Visual layout compiles to Outlook-safe table HTML. You can edit the HTML directly; the visual snapshot is
        preserved separately when you save.
      </p>
      <pre className="sob-readonly-html" aria-label="Compiled HTML preview">
        {compiledHtml.slice(0, 4000)}
        {compiledHtml.length > 4000 ? "\n…" : ""}
      </pre>
    </Modal>
  );
}

export function RawToVisualModal({ onRestore, onFresh, onStay }) {
  return (
    <Modal
      title="Open Visual designer"
      onClose={onStay}
      actions={
        <>
          <button type="button" className="sob-btn ghost" onClick={onStay}>
            Stay in Raw HTML
          </button>
          <button type="button" className="sob-btn ghost" onClick={onFresh}>
            Start fresh template
          </button>
          <button type="button" className="sob-btn primary" onClick={onRestore}>
            Restore last Visual
          </button>
        </>
      }
    >
      <p className="sob-meta">Choose how to return to the visual editor.</p>
      <ul className="sob-list">
        <li>
          <strong>Restore last Visual</strong> — uses the saved visual snapshot JSON.
        </li>
        <li>
          <strong>Start fresh</strong> — pick a starter layout (discards current Raw HTML in the editor).
        </li>
        <li>
          <strong>Stay in Raw HTML</strong> — keep editing HTML.
        </li>
      </ul>
    </Modal>
  );
}

export function TemplateGalleryModal({ layouts, onPick, onBlank, onClose }) {
  return (
    <Modal
      title="Starter layouts"
      onClose={onClose}
      actions={
        <button type="button" className="sob-btn ghost" onClick={onClose}>
          Close
        </button>
      }
    >
      <div className="sob-gallery">
        {layouts.map((layout) => (
          <button key={layout.id} type="button" className="sob-gallery-card" onClick={() => onPick(layout)}>
            <Thumb id={layout.thumb} />
            <span className="sob-gallery-name">{layout.name}</span>
            {layout.default ? <span className="sob-badge">Default</span> : null}
          </button>
        ))}
        <button type="button" className="sob-gallery-card sob-gallery-blank" onClick={onBlank}>
          <Thumb id="blank" />
          <span className="sob-gallery-name">Start Blank → Raw HTML</span>
        </button>
      </div>
    </Modal>
  );
}

function Thumb({ id }) {
  const svgs = {
    classic:
      '<svg viewBox="0 0 120 72" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="72" fill="#EAEFEF"/><rect x="8" y="10" width="40" height="18" fill="#0F766E" rx="2"/><rect x="8" y="34" width="70" height="6" fill="#11181C" rx="1"/><rect x="8" y="44" width="50" height="4" fill="#4B5B60" rx="1"/></svg>',
    headshot:
      '<svg viewBox="0 0 120 72" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="72" fill="#EAEFEF"/><rect x="8" y="12" width="50" height="48" fill="#fff" stroke="#D5DFE0"/><rect x="62" y="12" width="50" height="20" fill="#0F766E" rx="2"/></svg>',
    compact:
      '<svg viewBox="0 0 120 72" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="72" fill="#EAEFEF"/><rect x="8" y="20" width="60" height="6" fill="#11181C" rx="1"/><rect x="8" y="30" width="45" height="4" fill="#4B5B60" rx="1"/></svg>',
    minimal:
      '<svg viewBox="0 0 120 72" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="72" fill="#EAEFEF"/><rect x="8" y="24" width="55" height="6" fill="#11181C" rx="1"/><rect x="8" y="36" width="40" height="4" fill="#0F766E" rx="1"/></svg>',
    cta: '<svg viewBox="0 0 120 72" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="72" fill="#EAEFEF"/><rect x="8" y="14" width="50" height="5" fill="#11181C"/><rect x="8" y="42" width="36" height="12" fill="#0F766E" rx="2"/></svg>',
    legal:
      '<svg viewBox="0 0 120 72" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="72" fill="#EAEFEF"/><line x1="8" y1="40" x2="112" y2="40" stroke="#D5DFE0"/><rect x="8" y="48" width="90" height="3" fill="#4B5B60"/><rect x="8" y="54" width="80" height="3" fill="#4B5B60"/></svg>',
    exec:
      '<svg viewBox="0 0 120 72" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="72" fill="#EAEFEF"/><rect x="8" y="10" width="52" height="52" fill="#fff" stroke="#D5DFE0"/><rect x="64" y="10" width="48" height="14" fill="#0F766E" rx="2"/><rect x="64" y="30" width="40" height="4" fill="#11181C"/></svg>',
    blank:
      '<svg viewBox="0 0 120 72" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="72" fill="#EAEFEF" stroke-dasharray="4 3" stroke="#D5DFE0"/><text x="60" y="40" text-anchor="middle" font-size="11" fill="#4B5B60" font-family="sans-serif">HTML</text></svg>',
  };
  return (
    <span
      className="sob-thumb"
      aria-hidden="true"
      dangerouslySetInnerHTML={{ __html: svgs[id] || svgs.classic }}
    />
  );
}