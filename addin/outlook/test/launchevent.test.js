/*
 * Behavioural tests for src/launchevent.js (Phase 2d). Zero dependencies: Node's built-in
 * node:test runner and node:vm (Node 20+, no npm install needed).
 *
 *   node --test addin/outlook/test/launchevent.test.js   (or: npm test, from addin/outlook)
 *
 * The source runs in a fresh vm context with stubs for Office.js, fetch and MSAL. Its one import
 * (@azure/msal-browser) is replaced by a stub createNestablePublicClientApplication, so these
 * tests exercise SignOps' own logic, not MSAL. CI checks separately that the committed bundle is
 * a clean build of this same source. tests/test_addin_js.py runs this file from pytest.
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SRC_PATH = path.join(__dirname, "..", "src", "launchevent.js");
const IMPORT_RE = /^import \{ createNestablePublicClientApplication \} from "@azure\/msal-browser";$/m;
const CONFIG = {
  apiBase: "https://signops.example",
  clientId: "0a0b0c0d-1111-2222-3333-444444444444",
  tenantId: "11111111-2222-3333-4444-555555555555",
};
const SIGNATURE_HTML = "<p>Ada Lovelace</p>";

function loadSource() {
  const src = fs.readFileSync(SRC_PATH, "utf8");
  assert.equal((src.match(new RegExp(IMPORT_RE.source, "gm")) || []).length, 1, "expected exactly one MSAL import");
  return src.replace(IMPORT_RE, "");
}

// Runs one OnNewMessageCompose event. `from` is the compose From address (null = unreadable).
function runCompose({ from, addresses }) {
  const logs = [];
  const fetches = [];
  const setCalls = [];
  let completed = 0;
  let handler = null;
  let resolveDone;
  const done = new Promise((r) => (resolveDone = r));

  const item = {
    from: {
      getAsync(cb) {
        if (from === null) cb({ status: "failed", value: null });
        else cb({ status: "succeeded", value: { emailAddress: from } });
      },
    },
    body: {
      setSignatureAsync(html, options, cb) {
        setCalls.push({ html, options });
        cb({ status: "succeeded" });
      },
    },
  };
  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: { associate: (name, fn) => { if (name === "onNewMessageComposeHandler") handler = fn; } },
    context: {
      requirements: { isSetSupported: (name, ver) => name === "NestedAppAuth" && ver === "1.1" },
      mailbox: { item },
    },
  };
  const sandbox = {
    Office,
    SIGNOPS_ADDIN_CONFIG: CONFIG,
    console: { log: (msg) => logs.push(String(msg)) },
    setTimeout,
    clearTimeout,
    fetch: async (url, init) => {
      fetches.push({ url, init });
      return { status: 200, json: async () => ({ html: SIGNATURE_HTML, email: addresses[0], addresses }) };
    },
    createNestablePublicClientApplication: async () => ({
      acquireTokenSilent: async () => ({ accessToken: "test-access-token" }),
    }),
  };
  sandbox.globalThis = sandbox;
  const context = vm.createContext(sandbox);
  vm.runInContext(loadSource(), context, { filename: SRC_PATH });
  assert.equal(typeof handler, "function", "the handler must be registered with Office.actions.associate");
  handler({ completed: () => { completed += 1; resolveDone(); } });
  return done.then(() => new Promise((r) => setImmediate(r))).then(() => ({ logs, fetches, setCalls, completed }));
}

test("a From address that isn't one of the user's own throws from_not_user and inserts nothing", async () => {
  const r = await runCompose({ from: "shared@contoso.example", addresses: ["ada@contoso.example"] });
  assert.deepEqual(r.logs, ["SignOps add-in: from_not_user"]);
  assert.equal(r.setCalls.length, 0, "setSignatureAsync must not be called");
  assert.equal(r.completed, 1, "event.completed() exactly once: email is never blocked");
  assert.equal(r.fetches.length, 1);
  assert.equal(r.fetches[0].url, CONFIG.apiBase + "/api/addin/outlook/signature");
  assert.ok(!r.logs.join(" ").includes("shared@"), "logs carry reason codes only, never addresses");
});

test("the From comparison is case-insensitive and accepts any listed alias", async () => {
  const r = await runCompose({ from: "ADA.Lovelace@Contoso.example", addresses: ["ada@contoso.example", "ada.lovelace@contoso.example"] });
  assert.deepEqual(r.logs, ["SignOps add-in: inserted"]);
  assert.equal(r.setCalls.length, 1);
  assert.equal(r.setCalls[0].html, SIGNATURE_HTML);
  assert.equal(r.setCalls[0].options.coercionType, "html");
  assert.equal(r.completed, 1);
});

test("an unreadable From fails closed with from_unavailable", async () => {
  const r = await runCompose({ from: null, addresses: ["ada@contoso.example"] });
  assert.deepEqual(r.logs, ["SignOps add-in: from_unavailable"]);
  assert.equal(r.setCalls.length, 0);
  assert.equal(r.completed, 1);
});

// Loads the source once and returns fire(), which runs one compose event in that same runtime,
// so state cached across events (the MSAL client) is exercised. `tokens` is consumed in order:
// "throw" makes acquireTokenSilent reject, "hang" never settles, "hang-create" makes creating
// the client never settle, "" returns no token, anything else is the token.
// `scale` shrinks every timer in the source (1000 = a millisecond per second), so the token,
// fetch and guard limits run for real but fast; `delays` records what the source asked for.
function loadRuntime(tokens, scale = 1) {
  const logs = [];
  const delays = [];
  const stats = { created: 0, silentCalls: 0 };
  let handler = null;
  const item = {
    from: { getAsync: (cb) => cb({ status: "succeeded", value: { emailAddress: "ada@contoso.example" } }) },
    body: { setSignatureAsync: (html, options, cb) => cb({ status: "succeeded" }) },
  };
  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: { associate: (name, fn) => { if (name === "onNewMessageComposeHandler") handler = fn; } },
    context: {
      requirements: { isSetSupported: (name, ver) => name === "NestedAppAuth" && ver === "1.1" },
      mailbox: { item },
    },
  };
  const sandbox = {
    Office,
    SIGNOPS_ADDIN_CONFIG: CONFIG,
    console: { log: (msg) => logs.push(String(msg)) },
    setTimeout: (fn, ms) => { delays.push(ms); return setTimeout(fn, ms / scale); },
    clearTimeout,
    fetch: async () => ({ status: 200, json: async () => ({ html: SIGNATURE_HTML, addresses: ["ada@contoso.example"] }) }),
    createNestablePublicClientApplication: async () => {
      stats.created += 1;
      if (tokens[stats.silentCalls] === "hang-create") {
        stats.silentCalls += 1;
        await new Promise(() => {}); // the nested app auth bridge never answers
      }
      return {
        acquireTokenSilent: async () => {
          let next = tokens[stats.silentCalls++];
          if (typeof next === "function") next = await next(); // a call held open by the test
          if (next === "hang") return new Promise(() => {}); // never settles
          if (next === "throw") throw new Error("Nested app auth is not available");
          return { accessToken: next };
        },
      };
    },
  };
  sandbox.globalThis = sandbox;
  const context = vm.createContext(sandbox);
  vm.runInContext(loadSource(), context, { filename: SRC_PATH });
  const fire = () => new Promise((resolve) => handler({ completed: resolve }))
    .then(() => new Promise((r) => setImmediate(r)));
  return { fire, logs, stats, delays };
}

test("a failed silent token call drops the cached MSAL client, so the next compose retries with a new one", async () => {
  const rt = loadRuntime(["throw", "test-access-token"]);
  await rt.fire();
  await rt.fire();
  assert.deepEqual(rt.logs, ["SignOps add-in: error", "SignOps add-in: inserted"]);
  assert.equal(rt.stats.created, 2, "a client whose silent call failed must not be reused");
});

test("an empty token result also drops the cached client", async () => {
  const rt = loadRuntime(["", "test-access-token"]);
  await rt.fire();
  await rt.fire();
  assert.deepEqual(rt.logs, ["SignOps add-in: no_token", "SignOps add-in: inserted"]);
  assert.equal(rt.stats.created, 2);
});

test("a working MSAL client is created once and reused across composes", async () => {
  const rt = loadRuntime(["t1", "t2", "t3"]);
  await rt.fire();
  await rt.fire();
  await rt.fire();
  assert.deepEqual(rt.logs, Array(3).fill("SignOps add-in: inserted"));
  assert.equal(rt.stats.created, 1);
});

test("a late failure from an older client doesn't drop the client a newer compose created", async () => {
  // Composes A and B share client 1. A fails (client 1 dropped), C creates client 2, then B
  // fails late: client 2 must survive, so D reuses it.
  let failB;
  const heldB = new Promise((resolve) => { failB = () => resolve("throw"); });
  const rt = loadRuntime(["throw", () => heldB, "t-c", "t-d"]);
  const a = rt.fire();
  const b = rt.fire();
  await a;
  await rt.fire(); // C
  assert.equal(rt.stats.created, 2);
  failB();
  await b;
  await rt.fire(); // D
  assert.equal(rt.stats.created, 2, "B's late failure must not drop the newer client");
  assert.deepEqual(rt.logs, ["SignOps add-in: error", "SignOps add-in: inserted", "SignOps add-in: error", "SignOps add-in: inserted"]);
});

test("a silent call that hangs times out before the guard and drops the cached client", async () => {
  const rt = loadRuntime(["hang", "test-access-token"], 1000);
  await rt.fire();
  await rt.fire();
  assert.deepEqual(rt.logs, ["SignOps add-in: token_timeout", "SignOps add-in: inserted"]);
  assert.equal(rt.stats.created, 2, "a client whose silent call hung must not be reused");
  // Token limit plus fetch limit stays under the guard, so a slow token never eats the fetch.
  // First compose: guard, token limit (fired). Second: guard, token limit, fetch limit.
  assert.deepEqual(rt.delays, [20000, 10000, 20000, 10000, 8000]);
  const [guard, token, fetchLimit] = rt.delays.slice(2);
  assert.ok(token + fetchLimit < guard);
});

test("a client creation that hangs also times out and is dropped", async () => {
  const rt = loadRuntime(["hang-create", "test-access-token"], 1000);
  await rt.fire();
  await rt.fire();
  assert.deepEqual(rt.logs, ["SignOps add-in: token_timeout", "SignOps add-in: inserted"]);
  assert.equal(rt.stats.created, 2);
});

// Loads the source with an Office.onReady stub (web / mobile). Returns association counts,
// whether createNestable ran before onReady settled, and the globalThis handler.
function loadWithOnReady({ onReadyHang = false, scale = 1 } = {}) {
  const logs = [];
  const delays = [];
  const events = [];
  let topLevelAssociates = 0;
  let onReadyAssociates = 0;
  let inOnReady = false;
  let createBeforeReady = false;
  let readySettled = false;
  let handler = null;
  let resolveReady;
  const readyGate = new Promise((r) => { resolveReady = r; });

  const item = {
    from: { getAsync: (cb) => cb({ status: "succeeded", value: { emailAddress: "ada@contoso.example" } }) },
    body: { setSignatureAsync: (html, options, cb) => cb({ status: "succeeded" }) },
  };
  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: {
      associate: (name, fn) => {
        if (name !== "onNewMessageComposeHandler") return;
        handler = fn;
        if (inOnReady) onReadyAssociates += 1;
        else topLevelAssociates += 1;
      },
    },
    onReady(cb) {
      events.push("onReady");
      const finish = () => {
        inOnReady = true;
        try {
          if (typeof cb === "function") cb({ host: "Outlook" });
        } finally {
          inOnReady = false;
          readySettled = true;
        }
        return { host: "Outlook" };
      };
      if (onReadyHang) return new Promise(() => {}); // classic-Windows-like: never settles
      // Async settle so callers can observe top-level associate before the callback.
      return readyGate.then(finish);
    },
    context: {
      requirements: { isSetSupported: (name, ver) => name === "NestedAppAuth" && ver === "1.1" },
      mailbox: { item },
    },
  };
  const sandbox = {
    Office,
    SIGNOPS_ADDIN_CONFIG: CONFIG,
    console: { log: (msg) => logs.push(String(msg)) },
    setTimeout: (fn, ms) => { delays.push(ms); return setTimeout(fn, ms / scale); },
    clearTimeout,
    fetch: async () => ({ status: 200, json: async () => ({ html: SIGNATURE_HTML, addresses: ["ada@contoso.example"] }) }),
    createNestablePublicClientApplication: async () => {
      events.push("create");
      if (!readySettled) createBeforeReady = true;
      return { acquireTokenSilent: async () => ({ accessToken: "test-access-token" }) };
    },
  };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(loadSource(), sandbox, { filename: SRC_PATH });
  return {
    logs,
    delays,
    events,
    // Live getters: associate counts change after Office.onReady settles.
    get topLevelAssociates() { return topLevelAssociates; },
    get onReadyAssociates() { return onReadyAssociates; },
    get createBeforeReady() { return createBeforeReady; },
    get handler() { return handler; },
    sandbox,
    settleReady: () => resolveReady(),
    fire: () => new Promise((resolve) => handler({ completed: resolve }))
      .then(() => new Promise((r) => setImmediate(r))),
  };
}

test("exposes onNewMessageComposeHandler on globalThis and window, and associates at top level", () => {
  const rt = loadWithOnReady();
  assert.equal(typeof rt.sandbox.globalThis.onNewMessageComposeHandler, "function");
  assert.equal(rt.sandbox.window.onNewMessageComposeHandler, rt.sandbox.globalThis.onNewMessageComposeHandler);
  assert.equal(rt.handler, rt.sandbox.globalThis.onNewMessageComposeHandler);
  assert.ok(rt.topLevelAssociates >= 1, "classic Windows needs a top-level Office.actions.associate");
  assert.ok(rt.events.includes("onReady"), "Office.onReady must be called when the script loads");
});

test("associates again inside Office.onReady and waits for it before creating the MSAL client", async () => {
  const rt = loadWithOnReady();
  assert.equal(rt.onReadyAssociates, 0, "onReady callback has not run yet");
  rt.settleReady();
  await new Promise((r) => setImmediate(r));
  assert.ok(rt.onReadyAssociates >= 1, "Outlook mobile expects associate inside Office.onReady");
  await rt.fire();
  assert.equal(rt.createBeforeReady, false, "createNestablePublicClientApplication must await Office.onReady");
  assert.ok(rt.events.indexOf("onReady") < rt.events.indexOf("create"));
  assert.deepEqual(rt.logs, ["SignOps add-in: inserted"]);
});

test("a hanging Office.onReady times out so classic Windows still creates the MSAL client", async () => {
  const rt = loadWithOnReady({ onReadyHang: true, scale: 1000 });
  await rt.fire();
  assert.ok(rt.logs.includes("SignOps add-in: onready_timeout"));
  assert.ok(rt.logs.includes("SignOps add-in: inserted"));
  assert.ok(rt.delays.includes(3000), "ONREADY_TIMEOUT_MS must arm a timer");
  assert.ok(rt.events.includes("create"), "MSAL client is still created after the onReady timeout");
});
