import React from "react";
import { createRoot } from "react-dom/client";
import { BuilderApp } from "./BuilderApp.jsx";
import { ErrorBoundary } from "./components/ErrorBoundary.jsx";

/** @usewaypoint/email-builder is a pinned dependency for Phase 5; SignOps uses a custom visual_json compiler. */
export const SIGNOPS_EMAIL_BUILDER_PIN = "0.0.9";

let root = null;

export function mount(el, opts) {
  if (!el) throw new Error("SignOpsBuilder.mount: element required");
  root = createRoot(el);
  root.render(
    <ErrorBoundary onClose={opts?.onNavigateTemplates}>
      <BuilderApp opts={opts || {}} />
    </ErrorBoundary>
  );
}

export function unmount() {
  if (root) {
    root.unmount();
    root = null;
  }
}

if (typeof window !== "undefined") {
  window.SignOpsBuilder = { mount, unmount };
}