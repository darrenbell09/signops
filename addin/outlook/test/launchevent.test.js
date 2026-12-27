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
const SHARED_HTML = "<p>Support Desk</p>";

function loadSource() {
  const src = fs.readFileSync(SRC_PATH, "utf8");
  assert.equal((src.match(new RegExp(IMPORT_RE.source, "gm")) || []).length, 1, "expected exactly one MSAL import");
  return src.replace(IMPORT_RE, "");
}

function recipientsField(list, opts) {
  // opts.hang → never calls back; opts.fail → failed status; opts.sequence → successive reads
  const sequence = opts && Array.isArray(opts.sequence) ? opts.sequence.slice() : null;
  return {
    getAsync(cb) {
      if (opts && opts.hang) return;
      if (opts && opts.fail) {
        cb({ status: "failed", value: null });
        return;
      }
      if (sequence && sequence.length) {
        cb({ status: "succeeded", value: sequence.shift() });
        return;
      }
      cb({ status: "succeeded", value: Array.isArray(list) ? list : [] });
    },
  };
}

// Runs one event. `from` is the compose From address (null = unreadable).
// `eventName` defaults to onNewMessageComposeHandler.
// Optional `conversationId` / `subject` drive compose_type detection (reply/forward vs new).
// Optional `to`/`cc`/`bcc` (or `recipients`) stub Outlook recipient collections.
function runEvent({
  from,
  addresses,
  html,
  eventName,
  status,
  fetchImpl,
  conversationId,
  subject,
  to,
  cc,
  bcc,
  recipients,
  toOpts,
  ccOpts,
  bccOpts,
  responseExtra,
}) {
  const logs = [];
  const fetches = [];
  const setCalls = [];
  const handlers = {};
  let completed = 0;
  let resolveDone;
  const done = new Promise((r) => (resolveDone = r));

  const defaultRecipients = recipients !== undefined ? recipients : [];
  const item = {
    conversationId: conversationId === undefined ? null : conversationId,
    from: {
      getAsync(cb) {
        if (from === null) cb({ status: "failed", value: null });
        else cb({ status: "succeeded", value: { emailAddress: from } });
      },
    },
    to: recipientsField(to !== undefined ? to : defaultRecipients, toOpts),
    cc: recipientsField(cc !== undefined ? cc : [], ccOpts),
    bcc: recipientsField(bcc !== undefined ? bcc : [], bccOpts),
    body: {
      setSignatureAsync(htmlArg, options, cb) {
        setCalls.push({ html: htmlArg, options });
        cb({ status: "succeeded" });
      },
    },
  };
  if (subject !== undefined) {
    if (typeof subject === "string") {
      item.subject = subject;
    } else if (subject && typeof subject === "object") {
      item.subject = {
        getAsync(cb) {
          if (subject.hang) return; // never settles → detectComposeType times out → "new"
          if (subject.fail) cb({ status: "failed", value: null });
          else cb({ status: "succeeded", value: subject.value || "" });
        },
      };
    }
  }
  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: {
      associate: (name, fn) => {
        handlers[name] = fn;
      },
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
    setTimeout,
    clearTimeout,
    fetch: async (url, init) => {
      fetches.push({ url, init });
      if (fetchImpl) return fetchImpl(url, init);
      const code = status || 200;
      if (code !== 200) return { status: code, json: async () => ({ error: "x" }) };
      return {
        status: 200,
        json: async () => ({
          html: html || SIGNATURE_HTML,
          email: addresses[0],
          addresses,
          ...(responseExtra || {}),
        }),
      };
    },
    createNestablePublicClientApplication: async () => ({
      acquireTokenSilent: async () => ({ accessToken: "test-access-token" }),
    }),
  };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;
  const context = vm.createContext(sandbox);
  vm.runInContext(loadSource(), context, { filename: SRC_PATH });
  assert.equal(typeof handlers.onNewMessageComposeHandler, "function");
  assert.equal(typeof handlers.onMessageFromChangedHandler, "function");
  assert.equal(typeof handlers.onMessageRecipientsChangedHandler, "function");
  const name = eventName || "onNewMessageComposeHandler";
  const handler = handlers[name];
  assert.equal(typeof handler, "function", name + " must be registered with Office.actions.associate");
  handler({ completed: () => { completed += 1; resolveDone(); } });
  return done.then(() => new Promise((r) => setImmediate(r))).then(() => ({ logs, fetches, setCalls, completed, handlers, sandbox }));
}

test("compose, From-changed and Recipients-changed handlers are registered on associate, globalThis and window", () => {
  const r = runEvent({ from: "ada@contoso.example", addresses: ["ada@contoso.example"] });
  // Synchronous registration happens before the async compose work finishes.
  return r.then((out) => {
    assert.equal(typeof out.handlers.onNewMessageComposeHandler, "function");
    assert.equal(typeof out.handlers.onMessageFromChangedHandler, "function");
    assert.equal(typeof out.handlers.onMessageRecipientsChangedHandler, "function");
    assert.equal(out.sandbox.globalThis.onNewMessageComposeHandler, out.handlers.onNewMessageComposeHandler);
    assert.equal(out.sandbox.globalThis.onMessageFromChangedHandler, out.handlers.onMessageFromChangedHandler);
    assert.equal(
      out.sandbox.globalThis.onMessageRecipientsChangedHandler,
      out.handlers.onMessageRecipientsChangedHandler
    );
    assert.equal(out.sandbox.window.onMessageFromChangedHandler, out.handlers.onMessageFromChangedHandler);
    assert.equal(
      out.sandbox.window.onMessageRecipientsChangedHandler,
      out.handlers.onMessageRecipientsChangedHandler
    );
  });
});

test("a From address that isn't one of the returned addresses throws from_not_user and inserts nothing", async () => {
  const r = await runEvent({ from: "shared@contoso.example", addresses: ["ada@contoso.example"] });
  assert.deepEqual(r.logs, ["SignOps add-in: from_not_user"]);
  assert.equal(r.setCalls.length, 0, "setSignatureAsync must not be called");
  assert.equal(r.completed, 1, "event.completed() exactly once: email is never blocked");
  assert.equal(r.fetches.length, 1);
  assert.equal(
    r.fetches[0].url,
    CONFIG.apiBase + "/api/addin/outlook/signature?from_email=" +
      encodeURIComponent("shared@contoso.example") + "&compose_type=new"
  );
  assert.ok(!r.logs.join(" ").includes("shared@"), "logs carry reason codes only, never addresses");
});

test("passes from_email and inserts an authorized shared mailbox signature", async () => {
  const r = await runEvent({
    from: "support@contoso.example",
    addresses: ["support@contoso.example"],
    html: SHARED_HTML,
  });
  assert.deepEqual(r.logs, ["SignOps add-in: inserted"]);
  assert.equal(r.setCalls.length, 1);
  assert.equal(r.setCalls[0].html, SHARED_HTML);
  assert.equal(
    r.fetches[0].url,
    CONFIG.apiBase + "/api/addin/outlook/signature?from_email=" +
      encodeURIComponent("support@contoso.example") + "&compose_type=new"
  );
});

test("new mail (no conversationId / subject) sends compose_type=new", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    conversationId: "",
    subject: "",
  });
  assert.deepEqual(r.logs, ["SignOps add-in: inserted"]);
  assert.match(r.fetches[0].url, /compose_type=new/);
});

test("conversationId alone sends compose_type=reply", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    conversationId: "AAQkAGI=",
  });
  assert.deepEqual(r.logs, ["SignOps add-in: inserted"]);
  assert.match(r.fetches[0].url, /compose_type=reply/);
});

test("Re: subject without conversationId sends compose_type=reply", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    conversationId: null,
    subject: "Re: Quarterly update",
  });
  assert.match(r.fetches[0].url, /compose_type=reply/);
});

test("Fw:/Fwd: subject sends compose_type=forward", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    conversationId: "thread-1",
    subject: { value: "Fwd: Contract" },
  });
  assert.match(r.fetches[0].url, /compose_type=forward/);
  const r2 = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    subject: "Fw: Budget",
  });
  assert.match(r2.fetches[0].url, /compose_type=forward/);
});

test("subject detection timeout falls back to compose_type=new", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    conversationId: null,
    subject: { hang: true },
  });
  assert.deepEqual(r.logs, ["SignOps add-in: inserted"]);
  assert.match(r.fetches[0].url, /compose_type=new/);
});

test("OnMessageFromChanged inserts when From switches to an authorized address", async () => {
  const r = await runEvent({
    from: "support@contoso.example",
    addresses: ["support@contoso.example"],
    html: SHARED_HTML,
    eventName: "onMessageFromChangedHandler",
  });
  assert.deepEqual(r.logs, ["SignOps add-in: inserted"]);
  assert.equal(r.setCalls.length, 1);
  assert.equal(r.setCalls[0].html, SHARED_HTML);
});

test("OnMessageFromChanged clears the signature on a forbidden From (fail safe)", async () => {
  const r = await runEvent({
    from: "grace@contoso.example",
    addresses: ["ada@contoso.example"],
    eventName: "onMessageFromChangedHandler",
    status: 403,
  });
  assert.deepEqual(r.logs, ["SignOps add-in: http_403"]);
  assert.equal(r.setCalls.length, 1, "must clear leftover signature when From changes");
  assert.equal(r.setCalls[0].html, "");
  assert.equal(r.completed, 1);
});

test("OnNewMessageCompose does not clear on failure (leave the client's own signature)", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    status: 404,
  });
  assert.deepEqual(r.logs, ["SignOps add-in: http_404"]);
  assert.equal(r.setCalls.length, 0);
  assert.equal(r.completed, 1);
});

test("the From comparison is case-insensitive and accepts any listed alias", async () => {
  const r = await runEvent({
    from: "ADA.Lovelace@Contoso.example",
    addresses: ["ada@contoso.example", "ada.lovelace@contoso.example"],
  });
  assert.deepEqual(r.logs, ["SignOps add-in: inserted"]);
  assert.equal(r.setCalls.length, 1);
  assert.equal(r.setCalls[0].html, SIGNATURE_HTML);
  assert.equal(r.setCalls[0].options.coercionType, "html");
  assert.equal(r.completed, 1);
  assert.match(r.fetches[0].url, /from_email=ada\.lovelace%40contoso\.example/i);
  assert.match(r.fetches[0].url, /compose_type=new/);
});

test("an unreadable From fails closed with from_unavailable", async () => {
  const r = await runEvent({ from: null, addresses: ["ada@contoso.example"] });
  assert.deepEqual(r.logs, ["SignOps add-in: from_unavailable"]);
  assert.equal(r.setCalls.length, 0);
  assert.equal(r.completed, 1);
  assert.equal(r.fetches.length, 0, "must not call the API without a From address");
});

test("from.getAsync is used before the signature fetch", async () => {
  const order = [];
  const handlers = {};
  const item = {
    from: {
      getAsync(cb) {
        order.push("from");
        cb({ status: "succeeded", value: { emailAddress: "ada@contoso.example" } });
      },
    },
    body: {
      setSignatureAsync(html, options, cb) {
        cb({ status: "succeeded" });
      },
    },
  };
  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: { associate: (name, fn) => { handlers[name] = fn; } },
    context: {
      requirements: { isSetSupported: (name, ver) => name === "NestedAppAuth" && ver === "1.1" },
      mailbox: { item },
    },
  };
  let completed = 0;
  let resolveDone;
  const done = new Promise((r) => (resolveDone = r));
  const sandbox = {
    Office,
    SIGNOPS_ADDIN_CONFIG: CONFIG,
    console: { log: () => {} },
    setTimeout,
    clearTimeout,
    fetch: async () => {
      order.push("fetch");
      return { status: 200, json: async () => ({ html: SIGNATURE_HTML, addresses: ["ada@contoso.example"] }) };
    },
    createNestablePublicClientApplication: async () => ({
      acquireTokenSilent: async () => {
        order.push("token");
        return { accessToken: "test-access-token" };
      },
    }),
  };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;
  vm.runInContext(loadSource(), vm.createContext(sandbox), { filename: SRC_PATH });
  handlers.onNewMessageComposeHandler({ completed: () => { completed += 1; resolveDone(); } });
  await done;
  await new Promise((r) => setImmediate(r));
  // Token, From, and compose-type detection run in parallel; fetch must still wait for From.
  assert.equal(order.filter((s) => s === "token").length, 1);
  assert.equal(order.filter((s) => s === "from").length, 1);
  assert.equal(order[order.length - 1], "fetch");
  assert.ok(order.indexOf("from") < order.indexOf("fetch"));
  assert.ok(order.indexOf("token") < order.indexOf("fetch"));
  assert.equal(completed, 1);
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
    actions: {
      associate: (name, fn) => {
        if (name === "onNewMessageComposeHandler") handler = fn;
      },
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
  sandbox.window = sandbox;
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
  // Each compose also schedules COMPOSE_DETECT_MS (1500) alongside the token timeout.
  // First compose: guard, token limit, compose detect. Second: guard, token, compose detect, fetch.
  assert.deepEqual(rt.delays, [20000, 10000, 1500, 20000, 10000, 1500, 8000]);
  const guard = 20000;
  const token = 10000;
  const fetchLimit = 8000;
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
  const handlers = {};
  let resolveReady;
  const readyGate = new Promise((r) => { resolveReady = r; });

  const item = {
    from: { getAsync: (cb) => cb({ status: "succeeded", value: { emailAddress: "ada@contoso.example" } }) },
    to: { getAsync: (cb) => cb({ status: "succeeded", value: [] }) },
    cc: { getAsync: (cb) => cb({ status: "succeeded", value: [] }) },
    bcc: { getAsync: (cb) => cb({ status: "succeeded", value: [] }) },
    body: { setSignatureAsync: (html, options, cb) => cb({ status: "succeeded" }) },
  };
  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: {
      associate: (name, fn) => {
        handlers[name] = fn;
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
    get handler() { return handlers.onNewMessageComposeHandler; },
    get fromChangedHandler() { return handlers.onMessageFromChangedHandler; },
    handlers,
    sandbox,
    settleReady: () => resolveReady(),
    fire: () => new Promise((resolve) => handlers.onNewMessageComposeHandler({ completed: resolve }))
      .then(() => new Promise((r) => setImmediate(r))),
  };
}

test("exposes all three handlers on globalThis and window, and associates at top level", () => {
  const rt = loadWithOnReady();
  assert.equal(typeof rt.sandbox.globalThis.onNewMessageComposeHandler, "function");
  assert.equal(typeof rt.sandbox.globalThis.onMessageFromChangedHandler, "function");
  assert.equal(typeof rt.sandbox.globalThis.onMessageRecipientsChangedHandler, "function");
  assert.equal(rt.sandbox.window.onNewMessageComposeHandler, rt.sandbox.globalThis.onNewMessageComposeHandler);
  assert.equal(rt.sandbox.window.onMessageFromChangedHandler, rt.sandbox.globalThis.onMessageFromChangedHandler);
  assert.equal(
    rt.sandbox.window.onMessageRecipientsChangedHandler,
    rt.sandbox.globalThis.onMessageRecipientsChangedHandler
  );
  assert.equal(rt.handler, rt.sandbox.globalThis.onNewMessageComposeHandler);
  assert.equal(rt.fromChangedHandler, rt.sandbox.globalThis.onMessageFromChangedHandler);
  assert.ok(rt.topLevelAssociates >= 3, "classic Windows needs top-level associate for all handlers");
  assert.ok(rt.events.includes("onReady"), "Office.onReady must be called when the script loads");
});

test("associates all three handlers again inside Office.onReady and waits for it before creating the MSAL client", async () => {
  const rt = loadWithOnReady();
  assert.equal(rt.onReadyAssociates, 0, "onReady callback has not run yet");
  rt.settleReady();
  await new Promise((r) => setImmediate(r));
  assert.ok(rt.onReadyAssociates >= 3, "Outlook mobile expects associate inside Office.onReady for all handlers");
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

// ---- Internal vs. external fail-closed matrix -----------------------------------------

const INTERNAL_HTML = "<p>Compact Ada</p>";
const EXTERNAL_HTML = SIGNATURE_HTML;
const INTERNAL_SIG = {
  internal_mode: "compact",
  internal_domains: ["contoso.example"],
  internal_html: INTERNAL_HTML,
};

function loadHelpers() {
  const sandbox = {
    Office: {
      AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
      CoercionType: { Html: "html" },
      actions: { associate: () => {} },
      context: { requirements: { isSetSupported: () => true }, mailbox: { item: null } },
    },
    SIGNOPS_ADDIN_CONFIG: CONFIG,
    console: { log: () => {} },
    setTimeout,
    clearTimeout,
    fetch: async () => ({ status: 200, json: async () => ({}) }),
    createNestablePublicClientApplication: async () => ({ acquireTokenSilent: async () => ({}) }),
  };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(loadSource(), sandbox, { filename: SRC_PATH });
  return {
    applies: sandbox.__signopsInternalApplies,
    pick: sandbox.__signopsPickSignatureHtml,
    smtpDomain: sandbox.__signopsSmtpDomain,
  };
}

test("smtpDomain accepts SMTP and rejects Exchange DN / non-ASCII / empty", () => {
  const { smtpDomain } = loadHelpers();
  assert.equal(smtpDomain("Ada@Contoso.Example"), "contoso.example");
  assert.equal(smtpDomain("a@b.co"), "b.co");
  assert.equal(smtpDomain("/O=EXCHANGE/OU=org/CN=Ada"), null);
  assert.equal(smtpDomain("ada@bücher.example"), null); // no IDNA in add-in runtime
  assert.equal(smtpDomain("not-an-email"), null);
  assert.equal(smtpDomain(""), null);
  assert.equal(smtpDomain("ada@contoso.example "), "contoso.example");
});

test("fail-closed: empty recipients → EXTERNAL", () => {
  const { applies, pick } = loadHelpers();
  const sig = { html: EXTERNAL_HTML, ...INTERNAL_SIG };
  assert.equal(applies(sig, []), false);
  assert.equal(pick(sig, []), EXTERNAL_HTML);
});

test("fail-closed: all internal To/Cc/Bcc → compact or none", () => {
  const { applies, pick } = loadHelpers();
  const people = [
    { emailAddress: "a@contoso.example", recipientType: "user" },
    { emailAddress: "b@contoso.example", recipientType: "externalUser" },
  ];
  const compact = { html: EXTERNAL_HTML, ...INTERNAL_SIG };
  assert.equal(applies(compact, people), true);
  assert.equal(pick(compact, people), INTERNAL_HTML);
  const none = { html: EXTERNAL_HTML, internal_mode: "none", internal_domains: ["contoso.example"], internal_html: "" };
  assert.equal(pick(none, people), "");
});

test("fail-closed: mixed To/Cc/Bcc with one external domain → EXTERNAL", () => {
  const { applies, pick } = loadHelpers();
  const sig = { html: EXTERNAL_HTML, ...INTERNAL_SIG };
  const mixed = [
    { emailAddress: "a@contoso.example", recipientType: "user" },
    { emailAddress: "b@other.example", recipientType: "user" },
  ];
  assert.equal(applies(sig, mixed), false);
  assert.equal(pick(sig, mixed), EXTERNAL_HTML);
});

test("fail-closed: distributionList or other/missing type → EXTERNAL", () => {
  const { applies } = loadHelpers();
  const sig = { html: EXTERNAL_HTML, ...INTERNAL_SIG };
  assert.equal(applies(sig, [{ emailAddress: "list@contoso.example", recipientType: "distributionList" }]), false);
  assert.equal(applies(sig, [{ emailAddress: "a@contoso.example", recipientType: "other" }]), false);
  assert.equal(applies(sig, [{ emailAddress: "a@contoso.example" }]), false);
});

test("fail-closed: Exchange DN recipient → EXTERNAL", () => {
  const { applies } = loadHelpers();
  const sig = { html: EXTERNAL_HTML, ...INTERNAL_SIG };
  assert.equal(
    applies(sig, [{ emailAddress: "/O=EXCHANGE/OU=org/CN=Recipients/CN=Ada", recipientType: "user" }]),
    false
  );
});

test("fail-closed: suffix spoofing never matches (evil-acme.com / acme.com.evil.net)", () => {
  const { applies } = loadHelpers();
  const sig = {
    html: EXTERNAL_HTML,
    internal_mode: "compact",
    internal_domains: ["acme.com"],
    internal_html: INTERNAL_HTML,
  };
  assert.equal(applies(sig, [{ emailAddress: "x@evil-acme.com", recipientType: "user" }]), false);
  assert.equal(applies(sig, [{ emailAddress: "x@acme.com.evil.net", recipientType: "user" }]), false);
  assert.equal(applies(sig, [{ emailAddress: "x@acme.com", recipientType: "user" }]), true);
});

test("fail-closed: inactive rule (same / empty domains / missing internal_html for compact) → EXTERNAL", () => {
  const { applies, pick } = loadHelpers();
  assert.equal(applies({ html: EXTERNAL_HTML, internal_mode: "same", internal_domains: ["contoso.example"] }, [
    { emailAddress: "a@contoso.example", recipientType: "user" },
  ]), false);
  assert.equal(applies({ html: EXTERNAL_HTML, internal_mode: "compact", internal_domains: [] }, [
    { emailAddress: "a@contoso.example", recipientType: "user" },
  ]), false);
  const missingCompact = {
    html: EXTERNAL_HTML,
    internal_mode: "compact",
    internal_domains: ["contoso.example"],
    internal_html: "",
  };
  assert.equal(
    pick(missingCompact, [{ emailAddress: "a@contoso.example", recipientType: "user" }]),
    EXTERNAL_HTML
  );
});

test("integration: empty recipients on new compose uses EXTERNAL html", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    html: EXTERNAL_HTML,
    recipients: [],
    responseExtra: INTERNAL_SIG,
  });
  assert.equal(r.setCalls.length, 1);
  assert.equal(r.setCalls[0].html, EXTERNAL_HTML);
});

test("integration: all-internal recipients use compact internal_html", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    html: EXTERNAL_HTML,
    to: [{ emailAddress: "bob@contoso.example", recipientType: "user" }],
    cc: [{ emailAddress: "cara@contoso.example", recipientType: "externalUser" }],
    bcc: [],
    responseExtra: INTERNAL_SIG,
  });
  assert.equal(r.setCalls[0].html, INTERNAL_HTML);
});

test("integration: distributionList forces EXTERNAL", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    html: EXTERNAL_HTML,
    to: [{ emailAddress: "team@contoso.example", recipientType: "distributionList" }],
    responseExtra: INTERNAL_SIG,
  });
  assert.equal(r.setCalls[0].html, EXTERNAL_HTML);
});

test("integration: recipients API error / hang → EXTERNAL", async () => {
  const failed = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    html: EXTERNAL_HTML,
    toOpts: { fail: true },
    responseExtra: INTERNAL_SIG,
  });
  assert.equal(failed.setCalls[0].html, EXTERNAL_HTML);

  const hung = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    html: EXTERNAL_HTML,
    toOpts: { hang: true },
    responseExtra: INTERNAL_SIG,
  });
  assert.equal(hung.setCalls[0].html, EXTERNAL_HTML);
});

test("integration: mode none clears signature for all-internal recipients", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    html: EXTERNAL_HTML,
    to: [{ emailAddress: "bob@contoso.example", recipientType: "user" }],
    responseExtra: {
      internal_mode: "none",
      internal_domains: ["contoso.example"],
      internal_html: "",
    },
  });
  assert.equal(r.setCalls[0].html, "");
});

test("integration: race re-read prevents stale internal overwrite with external", async () => {
  // First read: all internal. Second read (re-read before set): includes external → EXTERNAL wins.
  const internalOnly = [{ emailAddress: "bob@contoso.example", recipientType: "user" }];
  const mixed = [
    { emailAddress: "bob@contoso.example", recipientType: "user" },
    { emailAddress: "eve@evil.example", recipientType: "user" },
  ];
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    html: EXTERNAL_HTML,
    toOpts: { sequence: [internalOnly, mixed] },
    responseExtra: INTERNAL_SIG,
  });
  assert.equal(r.setCalls[0].html, EXTERNAL_HTML, "re-read must win: external over stale internal");
});

test("integration: OnMessageRecipientsChanged handler inserts for authorized From", async () => {
  const r = await runEvent({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    html: EXTERNAL_HTML,
    eventName: "onMessageRecipientsChangedHandler",
    to: [{ emailAddress: "bob@contoso.example", recipientType: "user" }],
    responseExtra: INTERNAL_SIG,
  });
  assert.deepEqual(r.logs, ["SignOps add-in: inserted"]);
  assert.equal(r.setCalls[0].html, INTERNAL_HTML);
  assert.equal(r.completed, 1);
});

// ---- RecipientsChanged fetch-failure restore / clear ---------------------------------

/**
 * Load one VM and fire multiple handlers so the in-memory external HTML cache persists.
 * `state` is mutable: change `from`, recipients, fetchImpl between fires.
 */
function createPersistentRuntime(initial) {
  const state = Object.assign(
    {
      from: "ada@contoso.example",
      addresses: ["ada@contoso.example"],
      html: EXTERNAL_HTML,
      responseExtra: INTERNAL_SIG,
      to: [],
      cc: [],
      bcc: [],
      conversationId: null,
      fetchImpl: null,
      status: null,
    },
    initial || {}
  );
  const logs = [];
  const fetches = [];
  const setCalls = [];
  const handlers = {};

  const item = {
    get conversationId() {
      return state.conversationId;
    },
    from: {
      getAsync(cb) {
        if (state.from === null) cb({ status: "failed", value: null });
        else cb({ status: "succeeded", value: { emailAddress: state.from } });
      },
    },
    to: {
      getAsync(cb) {
        cb({ status: "succeeded", value: Array.isArray(state.to) ? state.to : [] });
      },
    },
    cc: {
      getAsync(cb) {
        cb({ status: "succeeded", value: Array.isArray(state.cc) ? state.cc : [] });
      },
    },
    bcc: {
      getAsync(cb) {
        cb({ status: "succeeded", value: Array.isArray(state.bcc) ? state.bcc : [] });
      },
    },
    body: {
      setSignatureAsync(htmlArg, options, cb) {
        setCalls.push({ html: htmlArg, options });
        cb({ status: "succeeded" });
      },
    },
  };
  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: { associate: (name, fn) => { handlers[name] = fn; } },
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
      if (state.fetchImpl) return state.fetchImpl(url, init);
      const code = state.status || 200;
      if (code !== 200) return { status: code, json: async () => ({ error: "x" }) };
      return {
        status: 200,
        json: async () => ({
          html: state.html || EXTERNAL_HTML,
          email: (state.addresses && state.addresses[0]) || state.from,
          addresses: state.addresses || [state.from],
          ...(state.responseExtra || {}),
        }),
      };
    },
    createNestablePublicClientApplication: async () => ({
      acquireTokenSilent: async () => ({ accessToken: "test-access-token" }),
    }),
  };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(loadSource(), sandbox, { filename: SRC_PATH });

  function fire(eventName) {
    const before = setCalls.length;
    return new Promise((resolve) => {
      handlers[eventName]({ completed: () => resolve() });
    }).then(() => new Promise((r) => setImmediate(r))).then(() => ({
      setCalls: setCalls.slice(before),
      allSetCalls: setCalls.slice(),
      logs: logs.slice(),
      fetches: fetches.slice(),
      sandbox,
    }));
  }

  return { state, fire, handlers, sandbox, setCalls, logs, fetches };
}

test("recipients-changed fetch fail with cached external HTML restores external", async () => {
  const rt = createPersistentRuntime({
    to: [{ emailAddress: "bob@contoso.example", recipientType: "user" }],
  });
  // Seed cache: successful compose stores EXTERNAL_HTML even when internal compact is applied.
  const first = await rt.fire("onNewMessageComposeHandler");
  assert.equal(first.setCalls[0].html, INTERNAL_HTML);
  assert.equal(
    rt.sandbox.__signopsCachedExternalHtml("ada@contoso.example", "new"),
    EXTERNAL_HTML
  );

  // User adds an external recipient; fetch fails → restore cached EXTERNAL.
  rt.state.to = [
    { emailAddress: "bob@contoso.example", recipientType: "user" },
    { emailAddress: "eve@evil.example", recipientType: "user" },
  ];
  rt.state.status = 503;
  const second = await rt.fire("onMessageRecipientsChangedHandler");
  assert.ok(second.setCalls.length >= 1, "must call setSignatureAsync on restore");
  assert.equal(second.setCalls[second.setCalls.length - 1].html, EXTERNAL_HTML);
  assert.ok(second.logs.some((l) => l.includes("restored_external")));
});

test("recipients-changed fetch fail with cold cache clears stale internal signature", async () => {
  const rt = createPersistentRuntime({
    to: [
      { emailAddress: "bob@contoso.example", recipientType: "user" },
      { emailAddress: "eve@evil.example", recipientType: "user" },
    ],
    status: 503,
  });
  // Cold runtime: no prior successful fetch for this sender.
  assert.equal(rt.sandbox.__signopsCachedExternalHtml("ada@contoso.example", "new"), null);
  const r = await rt.fire("onMessageRecipientsChangedHandler");
  assert.ok(r.setCalls.length >= 1);
  assert.equal(r.setCalls[r.setCalls.length - 1].html, "");
  assert.ok(r.logs.some((l) => l.includes("cleared_stale_internal")));
});

test("recipients-changed fetch fail does not reuse another sender's cached external HTML", async () => {
  const rt = createPersistentRuntime({
    from: "ada@contoso.example",
    addresses: ["ada@contoso.example"],
    to: [{ emailAddress: "bob@contoso.example", recipientType: "user" }],
  });
  await rt.fire("onNewMessageComposeHandler");
  assert.equal(
    rt.sandbox.__signopsCachedExternalHtml("ada@contoso.example", "new"),
    EXTERNAL_HTML
  );

  // Switch From to a different authorized mailbox; recipients-changed fetch fails.
  // Must NOT reuse Ada's cached HTML — cold for support@ → clear.
  rt.state.from = "support@contoso.example";
  rt.state.addresses = ["support@contoso.example"];
  rt.state.to = [
    { emailAddress: "bob@contoso.example", recipientType: "user" },
    { emailAddress: "eve@evil.example", recipientType: "user" },
  ];
  rt.state.status = 503;
  const r = await rt.fire("onMessageRecipientsChangedHandler");
  assert.equal(r.setCalls[r.setCalls.length - 1].html, "");
  assert.ok(r.logs.some((l) => l.includes("cleared_stale_internal")));
  assert.equal(
    rt.sandbox.__signopsCachedExternalHtml("support@contoso.example", "new"),
    null,
    "failed fetch must not populate another sender's cache"
  );
  assert.equal(
    rt.sandbox.__signopsCachedExternalHtml("ada@contoso.example", "new"),
    EXTERNAL_HTML,
    "previous sender cache remains but must not be applied"
  );
});
