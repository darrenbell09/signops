import React, { useEffect, useRef, useState } from "react";
import { SAMPLE_EMPLOYEE } from "../model/constants.js";
import { compileVisualHtml } from "../compile/html.js";
import { employeeMissingFields } from "../compile/merge.js";

export function CenterPreview({
  doc,
  brandKitSummary,
  employees,
  employeeId,
  onEmployeeChange,
  audience,
  onAudienceChange,
  messageKind,
  onMessageKindChange,
  narrow,
  onNarrowChange,
  rawHtml,
  editorMode,
  deliverabilityWarnings = [],
  onFetchDeliverability,
}) {
  const iframeRef = useRef(null);
  const [showDeliverability, setShowDeliverability] = useState(false);
  const employee =
    employees?.find((e) => String(e.id) === String(employeeId)) || employees?.[0] || SAMPLE_EMPLOYEE;
  const missing = employeeMissingFields(employee, ["email", "display_name", "job_title"]);

  const srcdoc =
    editorMode === "raw_html" && rawHtml
      ? wrapRawPreview(rawHtml, narrow)
      : compileVisualHtml(doc, { employee, brandKitSummary, audience, messageKind, narrow });

  useEffect(() => {
    const el = iframeRef.current;
    if (el) el.srcdoc = srcdoc;
  }, [srcdoc]);

  useEffect(() => {
    if (!onFetchDeliverability) return undefined;
    const t = setTimeout(() => {
      onFetchDeliverability({
        editorMode,
        doc,
        rawHtml,
        employeeId,
        audience,
        messageKind,
      });
    }, 350);
    return () => clearTimeout(t);
  }, [onFetchDeliverability, editorMode, doc, rawHtml, employeeId, audience, messageKind]);

  return (
    <section className="sob-center" aria-label="Signature preview">
      <PreviewContextBar
        employees={employees}
        employeeId={employeeId ?? employee?.id}
        onEmployeeChange={onEmployeeChange}
        missing={missing}
        audience={audience}
        onAudienceChange={onAudienceChange}
        messageKind={messageKind}
        onMessageKindChange={onMessageKindChange}
        narrow={narrow}
        onNarrowChange={onNarrowChange}
        deliverabilityWarnings={deliverabilityWarnings}
        showDeliverability={showDeliverability}
        onToggleDeliverability={() => setShowDeliverability((v) => !v)}
      />
      {showDeliverability ? (
        <DeliverabilityPanel warnings={deliverabilityWarnings} />
      ) : null}
      <div className={`sob-email-frame${narrow ? " is-narrow" : ""}`}>
        <div className="sob-email-chrome">
          <span className="sob-meta">Message</span>
        </div>
        {editorMode === "visual" && !doc.root.length ? (
          <p className="sob-empty">Blank template. Add a block from the left to begin.</p>
        ) : null}
        {/* Never hidden: Chrome can leave a sandboxed frame blank after it was hidden. */}
        <iframe
          ref={iframeRef}
          className="sob-preview-iframe"
          title="Signature preview"
          sandbox=""
          srcDoc={srcdoc}
        />
      </div>
    </section>
  );
}

function PreviewContextBar({
  employees,
  employeeId,
  onEmployeeChange,
  missing,
  audience,
  onAudienceChange,
  messageKind,
  onMessageKindChange,
  narrow,
  onNarrowChange,
  deliverabilityWarnings,
  showDeliverability,
  onToggleDeliverability,
}) {
  const n = (deliverabilityWarnings || []).length;
  const badgeLabel = n ? `Deliverability: ${n} warning${n === 1 ? "" : "s"}` : "Deliverability: OK";
  return (
    <div className="sob-context-bar">
      <label className="sob-context-field">
        Preview employee
        <select value={employeeId ?? ""} onChange={(e) => onEmployeeChange(e.target.value || null)}>
          <option value="">Sample Employee</option>
          {(employees || []).map((emp) => (
            <option key={emp.id} value={emp.id}>
              {emp.display_name || [emp.first_name, emp.last_name].filter(Boolean).join(" ") || emp.email}
            </option>
          ))}
        </select>
      </label>
      {missing.length ? (
        <span className="sob-badge sob-badge-warn">Missing: {missing.join(", ")}</span>
      ) : null}
      <button
        type="button"
        className={`sob-badge sob-deliverability-badge${n ? " sob-badge-warn" : " sob-badge-ok"}${showDeliverability ? " is-open" : ""}`}
        onClick={onToggleDeliverability}
        aria-expanded={showDeliverability}
        aria-controls="sob-deliverability-panel"
      >
        {badgeLabel}
      </button>
      <ToggleGroup
        label="Audience"
        value={audience}
        options={[
          ["external", "External"],
          ["internal", "Internal"],
        ]}
        onChange={onAudienceChange}
      />
      <ToggleGroup
        label="Message"
        value={messageKind}
        options={[
          ["new", "New email"],
          ["reply", "Reply/Forward"],
        ]}
        onChange={onMessageKindChange}
      />
      <ToggleGroup
        label="Viewport"
        value={narrow ? "narrow" : "desktop"}
        options={[
          ["desktop", "Desktop"],
          ["narrow", "Narrow 360px"],
        ]}
        onChange={(v) => onNarrowChange(v === "narrow")}
      />
    </div>
  );
}

function DeliverabilityPanel({ warnings }) {
  const list = warnings || [];
  return (
    <div className="sob-deliverability-panel" id="sob-deliverability-panel" role="region" aria-label="Deliverability warnings">
      {list.length === 0 ? (
        <p className="sob-meta">No deliverability warnings for this preview.</p>
      ) : (
        <ul className="sob-deliverability-list">
          {list.map((w) => (
            <li key={w.code}>
              <strong>{w.code}</strong>
              <span>{w.message}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="sob-meta">Advisory only — these checks never block saving a template.</p>
    </div>
  );
}

function ToggleGroup({ label, value, options, onChange }) {
  return (
    <div className="sob-toggle-group" role="group" aria-label={label}>
      {options.map(([id, text]) => (
        <button
          key={id}
          type="button"
          className={`sob-tab sob-tab-sm${value === id ? " is-active" : ""}`}
          onClick={() => onChange(id)}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

function wrapRawPreview(html, narrow) {
  const width = narrow ? "360" : "580";
  const safe = String(html || "");
  return `<!DOCTYPE html><html><head><meta charset="utf-8"/></head><body style="margin:0;padding:12px;background:#F4F6F6;"><table width="${width}" cellpadding="0" cellspacing="0"><tr><td style="padding:16px;background:#fff;">${safe}</td></tr></table></body></html>`;
}