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

function makeOffice({ from, handlers, setResult = "succeeded" }) {
  const setCalls = [];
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
        cb({ status: setResult });
      },
    },
  };
  const associated = {};
  const Office = {
    AsyncResultStatus: { Succeeded: "succeeded", Failed: "failed" },
    CoercionType: { Html: "html" },
    actions: {
      associate: (name, fn) => {
        associated[name] = fn;
        if (handlers) handlers[name] = fn;
      },
    },
    context: {
      requirements: { isSetSupported: (name, ver) => name === "NestedAppAuth" && ver === "1.1" },
      mailbox: { item },
    },
  };
  return { Office, item, setCalls, associated };
}

// Runs one event. `eventName` defaults to OnNewMessageCompose.
// `fetchImpl` may return a Response-like object or throw.
function runEvent({ from, addresses, html, eventName, status, fetchImpl }) {
  const logs = [];
  const fetches = [];
  const handlers = {};
  const { Office, setCalls } = makeOffice({ from, handlers });
  let completed = 0;
  let resolveDone;
  const done = new Promise((r) => (resolveDone = r));

  const context = vm.createContext({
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
        }),
      };
    },
    createNestablePublicClientApplication: async () => ({
      acquireTokenSilent: async () => ({ accessToken: "test-access-token" }),
    }),
  });
  vm.runInContext(loadSource(), context, { filename: SRC_PATH });
  const name = eventName || "onNewMessageComposeHandler";
  const handler = handlers[name];
  assert.equal(typeof handler, "function", name + " must be registered with Office.actions.associate");
  assert.equal(typeof handlers.onMessageFromChangedHandler, "function", "OnMessageFromChanged must be registered");
  handler({ completed: () => { completed += 1; resolveDone(); } });
  return done.then(() => new Promise((r) => setImmediate(r))).then(() => ({ logs, fetches, setCalls, completed }));
}

test("both compose and From-changed handlers are registered", async () => {
  const handlers = {};
  const { Office } = makeOffice({ from: "ada@contoso.example", handlers });
  const context = vm.createContext({
    Office,
    SIGNOPS_ADDIN_CONFIG: CONFIG,
    console: { log: () => {} },
    setTimeout,
    clearTimeout,
    fetch: async () => ({ status: 200, json: async () => ({ html: "x", addresses: ["ada@contoso.example"] }) }),
    createNestablePublicClientApplication: async () => ({
      acquireTokenSilent: async () => ({ accessToken: "t" }),
    }),
  });
  vm.runInContext(loadSource(), context, { filename: SRC_PATH });
  assert.equal(typeof handlers.onNewMessageComposeHandler, "function");
  assert.equal(typeof handlers.onMessageFromChangedHandler, "function");
});

test("a From address that isn't one of the returned addresses throws from_not_user and inserts nothing", async () => {
  const r = await runEvent({ from: "shared@contoso.example", addresses: ["ada@contoso.example"] });
  assert.deepEqual(r.logs, ["SignOps add-in: from_not_user"]);
  assert.equal(r.setCalls.length, 0, "setSignatureAsync must not be called");
  assert.equal(r.completed, 1, "event.completed() exactly once: email is never blocked");
  assert.equal(r.fetches.length, 1);
  assert.equal(
    r.fetches[0].url,
    CONFIG.apiBase + "/api/addin/outlook/signature?from_email=" + encodeURIComponent("shared@contoso.example")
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
    CONFIG.apiBase + "/api/addin/outlook/signature?from_email=" + encodeURIComponent("support@contoso.example")
  );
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
  assert.match(r.fetches[0].url, /from_email=ada\.lovelace%40contoso\.example$/i);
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
  const { Office, setCalls } = makeOffice({
    from: "ada@contoso.example",
    handlers,
  });
  // Wrap getAsync to record order.
  const original = Office.context.mailbox.item.from.getAsync;
  Office.context.mailbox.item.from.getAsync = (cb) => {
    order.push("from");
    original(cb);
  };
  let completed = 0;
  let resolveDone;
  const done = new Promise((r) => (resolveDone = r));
  const context = vm.createContext({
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
  });
  vm.runInContext(loadSource(), context, { filename: SRC_PATH });
  handlers.onNewMessageComposeHandler({ completed: () => { completed += 1; resolveDone(); } });
  await done;
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(order, ["token", "from", "fetch"]);
  assert.equal(setCalls.length, 1);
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
  const context = vm.createContext({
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
  });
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
