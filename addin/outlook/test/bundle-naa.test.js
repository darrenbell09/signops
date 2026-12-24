/*
 * Smoke test for the committed launchevent.bundle.js (Phase 2d): the real bundled MSAL must reach
 * office.js' nested app auth initializer only after the add-in has called Office.onReady().
 *
 *   node --test addin/outlook/test/bundle-naa.test.js   (or: npm test, from addin/outlook)
 *
 * Why: in Outlook on the web and new Outlook, office.js only sets up the NAA bridge
 * (window.__initializeNestedAppAuth) once the add-in has called Office.onReady() or set
 * Office.initialize. Otherwise it warns, skips the setup, MSAL falls back to non-nested mode,
 * acquireTokenSilent fails and no signature is inserted. The stub below mirrors that gate.
 * Zero dependencies (node:test, node:vm); no network: fetch is stubbed.
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { webcrypto } = require("node:crypto");

const BUNDLE_PATH = path.join(__dirname, "..", "launchevent.bundle.js");
const CONFIG = {
  apiBase: "https://signops.example",
  clientId: "0a0b0c0d-1111-2222-3333-444444444444",
  tenantId: "11111111-2222-3333-4444-555555555555",
};

function runBundle() {
  const events = [];
  let handler = null;
  let completed = 0;
  let resolveDone;
  const done = new Promise((r) => (resolveDone = r));

  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: { associate: (name, fn) => { if (name === "onNewMessageComposeHandler") handler = fn; } },
    onReady(cb) {
      events.push("onReady");
      if (typeof cb === "function") cb({ host: "Outlook" });
      return Promise.resolve({ host: "Outlook" });
    },
    context: {
      requirements: { isSetSupported: (name) => name === "NestedAppAuth" },
      mailbox: { item: { from: { getAsync: (cb) => cb({ status: "failed" }) }, body: { setSignatureAsync() {} } } },
    },
  };
  const sandbox = {
    Office,
    SIGNOPS_ADDIN_CONFIG: CONFIG,
    console: { log() {}, warn() {}, error() {}, info() {}, debug() {}, trace() {} },
    setTimeout, clearTimeout, setInterval, clearInterval, queueMicrotask,
    TextEncoder, TextDecoder, URL, URLSearchParams, AbortController, atob, btoa,
    crypto: webcrypto,
    navigator: { userAgent: "node-test" },
    location: { href: "https://outlook.example/", origin: "https://outlook.example", hash: "", search: "" },
    fetch: async (url) => {
      events.push("fetch " + String(url).replace(CONFIG.apiBase, ""));
      return { status: 401, ok: false, json: async () => ({}) };
    },
    // office.js (web runtime): NAA is only initialised after Office.onReady()/Office.initialize.
    __initializeNestedAppAuth: async () => {
      events.push(events.includes("onReady") ? "naa_init" : "naa_init_without_onready");
    },
  };
  sandbox.window = sandbox;
  sandbox.self = sandbox;
  sandbox.globalThis = sandbox;
  vm.runInContext(fs.readFileSync(BUNDLE_PATH, "utf8"), vm.createContext(sandbox), { filename: BUNDLE_PATH });
  return { events, handler, done, complete: () => { completed += 1; resolveDone(); }, completedCount: () => completed };
}

test("the bundle calls Office.onReady at load and registers the handler at top level", () => {
  const r = runBundle();
  assert.ok(r.events.includes("onReady"), "Office.onReady() must be called when the script loads (web runtime NAA)");
  assert.equal(typeof r.handler, "function", "Office.actions.associate must run at top level");
});

test("MSAL initialises nested app auth only after Office.onReady, and the event still completes", async () => {
  const r = runBundle();
  r.handler({ completed: r.complete });
  await r.done;
  assert.equal(r.completedCount(), 1, "event.completed() exactly once");
  assert.ok(!r.events.includes("naa_init_without_onready"), "NAA was initialised before Office.onReady(): " + r.events.join(", "));
  assert.ok(r.events.includes("naa_init"), "bundled MSAL never asked office.js to initialise NAA: " + r.events.join(", "));
  assert.ok(r.events.indexOf("onReady") < r.events.indexOf("naa_init"));
});

test("after a failed silent token call the bundle builds a fresh MSAL client for the next compose", async () => {
  // Devin #41: if the first event's client fell back to non-nested mode, caching it would fail
  // every later event in this runtime. Here every silent call fails (the stub bridge gives MSAL
  // nothing), so each compose must initialise NAA again with a new client.
  const r = runBundle();
  for (let i = 0; i < 2; i++) {
    let resolveOne;
    const one = new Promise((res) => (resolveOne = res));
    r.handler({ completed: resolveOne });
    await one;
  }
  const inits = r.events.filter((e) => e === "naa_init").length;
  assert.equal(inits, 2, "expected one NAA initialisation per compose after failures: " + r.events.join(", "));
});
