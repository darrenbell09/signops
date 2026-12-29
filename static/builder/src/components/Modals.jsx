import React, { useEffect, useRef } from "react";

export function Modal({ title, children, actions, onClose, wide = false }) {
  const ref = useRef(null);
  useEffect(() => {
    if (!ref.current.contains(document.activeElement)) ref.current.focus();
  }, []);
  return (
    <div className="sob-modal-backdrop" role="presentation" onClick={onClose}>
      <div
        ref={ref}
        tabIndex={-1}
        onKeyDown={(e) => e.key === "Escape" && onClose?.()}
        className={`sob-modal${wide ? " is-wide" : ""}`}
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
