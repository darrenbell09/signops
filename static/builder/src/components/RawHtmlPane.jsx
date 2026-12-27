import React from "react";

export function RawHtmlPane({ html, onChange }) {
  return (
    <section className="sob-raw-pane" aria-label="Raw HTML editor">
      <p className="sob-meta">
        Outlook-safe table HTML only. Scripts and external stylesheets are stripped on save by the server.
      </p>
      <textarea
        className="sob-raw-textarea"
        value={html}
        onChange={(e) => onChange(e.target.value)}
        spellCheck={false}
        aria-label="HTML body"
      />
    </section>
  );
}