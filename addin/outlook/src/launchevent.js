/*
 * SignOps Outlook add-in: event-based signature insertion (Phase 2d).
 * See docs/phase2d-outlook-addin.md.
 *
 * On OnNewMessageCompose and OnMessageFromChanged: get an access token for SignOps' own API
 * through nested app authentication (silent only), read the compose From address, fetch the
 * rendered signature for that From (own mailbox, or an IT-authorized shared mailbox), and set
 * it with body.setSignatureAsync. Any failure inserts nothing (and on From-changed, clears a
 * previous SignOps signature); email is never blocked. Every path calls event.completed().
 *
 * Classic Outlook on Windows runs this file in a JavaScript-only runtime: one file, no imports
 * at runtime (MSAL is bundled in by build.sh), Office.onReady callbacks don't run there, absolute
 * URLs only. Outlook on the web, new Outlook, and Outlook mobile load it from commands.html
 * instead, and there the add-in MUST call Office.onReady(): office.js only sets up nested app
 * auth for MSAL (window.__initializeNestedAppAuth) after Office.onReady() or Office.initialize.
 * Mobile WebViews may also look up the handler on globalThis/window and expect associate inside
 * onReady; classic Windows still needs a top-level associate. Await onReady (with a timeout so
 * classic Windows never hangs) before creating the MSAL client.
 * SignOps prepends `var SIGNOPS_ADDIN_CONFIG = {...};` (host, client ID, tenant) when serving.
 * Logs carry short reason codes only: never tokens, addresses or signature HTML.
 */
/* global Office, SIGNOPS_ADDIN_CONFIG, console, fetch, setTimeout, clearTimeout, globalThis, window */

import { createNestablePublicClientApplication } from "@azure/msal-browser";

const TOKEN_TIMEOUT_MS = 10000; // client creation plus the silent call
const FETCH_TIMEOUT_MS = 8000;
const GUARD_MS = 20000; // well under the 60 s mobile and ~300 s desktop limits; > TOKEN + FETCH
const ONREADY_TIMEOUT_MS = 3000; // classic Windows JS-only never settles onReady
const COMPOSE_DETECT_MS = 1500; // subject.getAsync fallback; never block insertion long
const MAX_SIGNATURE_CHARS = 30000; // Office.Body.setSignatureAsync limit
const GUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const REPLY_SUBJECT_RE = /^re\s*:/i;
const FORWARD_SUBJECT_RE = /^(fw|fwd)\s*:/i;

let pcaPromise = null;
let officeReadyPromise = null;

function log(code) {
  try {
    console.log("SignOps add-in: " + code);
  } catch (e) {
    // logging must never throw
  }
}

function readConfig() {
  const cfg = typeof SIGNOPS_ADDIN_CONFIG !== "undefined" ? SIGNOPS_ADDIN_CONFIG : null;
  if (
    !cfg ||
    typeof cfg.apiBase !== "string" ||
    cfg.apiBase.indexOf("https://") !== 0 ||
    !GUID_RE.test(cfg.clientId || "") ||
    !GUID_RE.test(cfg.tenantId || "")
  ) {
    return null;
  }
  return cfg;
}

function naaSupported() {
  try {
    return Office.context.requirements.isSetSupported("NestedAppAuth", "1.1");
  } catch (e) {
    return false;
  }
}

function associateComposeHandler() {
  try {
    if (typeof Office !== "undefined" && Office.actions && typeof Office.actions.associate === "function") {
      Office.actions.associate("onNewMessageComposeHandler", onNewMessageComposeHandler);
      Office.actions.associate("onMessageFromChangedHandler", onMessageFromChangedHandler);
    }
  } catch (e) {
    log("associate_failed");
  }
}

function exposeComposeHandler() {
  try {
    if (typeof globalThis !== "undefined") {
      globalThis.onNewMessageComposeHandler = onNewMessageComposeHandler;
      globalThis.onMessageFromChangedHandler = onMessageFromChangedHandler;
    }
  } catch (e) {
    // ignore: some hosts have a read-only globalThis
  }
  try {
    if (typeof window !== "undefined") {
      window.onNewMessageComposeHandler = onNewMessageComposeHandler;
      window.onMessageFromChangedHandler = onMessageFromChangedHandler;
    }
  } catch (e) {
    // ignore: classic Windows JS-only may have no window
  }
}

// Resolve once Office is ready (or after a short timeout). Classic Windows never runs onReady
// callbacks; timing out lets MSAL still start there. Web / mobile must wait so nested app auth
// is wired before createNestablePublicClientApplication.
function ensureOfficeReady() {
  if (officeReadyPromise) return officeReadyPromise;
  if (typeof Office === "undefined" || typeof Office.onReady !== "function") {
    officeReadyPromise = Promise.resolve();
    return officeReadyPromise;
  }
  officeReadyPromise = new Promise((resolve) => {
    let settled = false;
    const done = () => {
      if (settled) return;
      settled = true;
      resolve();
    };
    try {
      const ready = Office.onReady(() => {
        // Outlook mobile / WebView: associate after onReady so the host sees the handlers.
        associateComposeHandler();
        done();
      });
      if (ready && typeof ready.then === "function") {
        ready.then(done, () => {
          log("onready_failed");
          done();
        });
      }
      setTimeout(() => {
        if (!settled) {
          log("onready_timeout");
          done();
        }
      }, ONREADY_TIMEOUT_MS);
    } catch (e) {
      log("onready_failed");
      done();
    }
  });
  return officeReadyPromise;
}

function getPca(cfg) {
  if (!pcaPromise) {
    // Wait for Office.onReady (or its timeout) before MSAL so web/mobile get the NAA bridge.
    pcaPromise = ensureOfficeReady()
      .then(() =>
        createNestablePublicClientApplication({
          auth: {
            clientId: cfg.clientId,
            authority: "https://login.microsoftonline.com/" + cfg.tenantId,
          },
          cache: { cacheLocation: "memoryStorage" },
        })
      )
      .catch((e) => {
        pcaPromise = null;
        throw e;
      });
  }
  return pcaPromise;
}

// Drop the cached client, unless another event already replaced it.
function forgetPca(promise) {
  if (pcaPromise === promise) pcaPromise = null;
}

async function getToken(cfg) {
  const current = getPca(cfg);
  // Silent only: event handlers can't show UI. Admin consent is granted in advance.
  let result;
  try {
    // One limit for creating the client and the silent call: either can hang (a host whose
    // nested app auth bridge never answers). Without it the guard completes the event but the
    // hung client stays cached, so every later compose would hang on it too.
    result = await withTimeout(
      current.then((pca) =>
        pca.acquireTokenSilent({
          scopes: ["api://" + cfg.clientId + "/access_as_user"],
        })
      ),
      TOKEN_TIMEOUT_MS,
      "token_timeout"
    );
  } catch (e) {
    // If an event fired before office.js had set up nested app auth, MSAL fell back to its
    // non-nested client and every later silent call would fail the same way for the life of
    // this runtime. Forget the client (failed or timed out) so the next compose creates a
    // fresh one.
    forgetPca(current);
    throw e;
  }
  if (!result || typeof result.accessToken !== "string" || !result.accessToken) {
    forgetPca(current);
    throw new Error("no_token");
  }
  return result.accessToken;
}

function withTimeout(promise, ms, code) {
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(code)), ms);
  });
  return Promise.race([promise, timeout]).then(
    (v) => {
      clearTimeout(timer);
      return v;
    },
    (e) => {
      clearTimeout(timer);
      throw e;
    }
  );
}

function composeTypeFromSubject(subject) {
  const text = String(subject || "").trim();
  if (FORWARD_SUBJECT_RE.test(text)) return "forward";
  if (REPLY_SUBJECT_RE.test(text)) return "reply";
  return null;
}

function readSubject(item) {
  return new Promise((resolve) => {
    if (!item) {
      resolve("");
      return;
    }
    // Some hosts expose subject as a plain string on compose items.
    if (typeof item.subject === "string") {
      resolve(item.subject);
      return;
    }
    if (item.subject && typeof item.subject.getAsync === "function") {
      try {
        item.subject.getAsync((r) => {
          if (r && r.status === Office.AsyncResultStatus.Succeeded) {
            resolve(String(r.value || ""));
          } else {
            resolve("");
          }
        });
      } catch (e) {
        resolve("");
      }
      return;
    }
    resolve("");
  });
}

// Detect new vs reply/forward. Fail-safe: any error or timeout → "new" (full signature).
async function detectComposeType(item) {
  try {
    const cid = item && item.conversationId;
    if (typeof cid === "string" && cid.trim()) {
      // conversationId is set on reply/forward; empty/null on a brand-new message.
      // Prefer subject when available so forward can be distinguished from reply.
      try {
        const subject = await withTimeout(readSubject(item), COMPOSE_DETECT_MS, "compose_detect_timeout");
        const fromSubject = composeTypeFromSubject(subject);
        if (fromSubject) return fromSubject;
      } catch (e) {
        // Subject timed out or failed; conversationId alone still means reply/forward.
      }
      return "reply";
    }
    const subject = await withTimeout(readSubject(item), COMPOSE_DETECT_MS, "compose_detect_timeout");
    const fromSubject = composeTypeFromSubject(subject);
    if (fromSubject) return fromSubject;
  } catch (e) {
    // detection must never block signature insertion
  }
  return "new";
}

function signatureUrl(cfg, fromEmail, composeType) {
  const parts = [];
  if (fromEmail) {
    parts.push("from_email=" + encodeURIComponent(fromEmail));
  }
  parts.push("compose_type=" + encodeURIComponent(composeType || "new"));
  return cfg.apiBase + "/api/addin/outlook/signature?" + parts.join("&");
}

async function fetchSignature(cfg, token, fromEmail, composeType) {
  const url = signatureUrl(cfg, fromEmail, composeType);
  const res = await withTimeout(
    fetch(url, {
      method: "GET",
      headers: { Authorization: "Bearer " + token },
      credentials: "omit",
      cache: "no-cache",
    }),
    FETCH_TIMEOUT_MS,
    "fetch_timeout"
  );
  if (res.status !== 200) {
    throw new Error("http_" + res.status);
  }
  const body = await res.json();
  if (
    !body ||
    typeof body.html !== "string" ||
    !body.html ||
    body.html.length > MAX_SIGNATURE_CHARS ||
    !Array.isArray(body.addresses)
  ) {
    throw new Error("bad_response");
  }
  return body;
}

// The compose From address, or "" when it can't be read. Fails closed: no fallback to the
// mailbox owner's address, because a shared or delegated From must never get the user's
// personal signature by accident. item.from.getAsync is Mailbox 1.7; setSignatureAsync is 1.10.
function fromAddress(item) {
  return new Promise((resolve) => {
    if (!item || !item.from || typeof item.from.getAsync !== "function") {
      resolve("");
      return;
    }
    try {
      item.from.getAsync((r) => {
        if (r && r.status === Office.AsyncResultStatus.Succeeded && r.value && r.value.emailAddress) {
          resolve(String(r.value.emailAddress).toLowerCase());
        } else {
          resolve("");
        }
      });
    } catch (e) {
      resolve("");
    }
  });
}

function setSignature(item, html) {
  return new Promise((resolve, reject) => {
    item.body.setSignatureAsync(html, { coercionType: Office.CoercionType.Html }, (r) => {
      if (r.status === Office.AsyncResultStatus.Succeeded) {
        resolve();
      } else {
        reject(new Error("set_failed"));
      }
    });
  });
}

async function clearSignature(item) {
  try {
    await setSignature(item, "");
  } catch (e) {
    // clearing must never block compose
  }
}

async function insertSignature(isDone, options) {
  const clearOnFailure = !!(options && options.clearOnFailure);
  const cfg = readConfig();
  if (!cfg) throw new Error("not_configured");
  if (!naaSupported()) throw new Error("naa_unsupported");
  const item = Office.context.mailbox.item;
  if (!item || !item.body || typeof item.body.setSignatureAsync !== "function") {
    throw new Error("set_signature_unsupported");
  }
  let from = "";
  try {
    // Token, From, and compose-type detection in parallel so reply detection never
    // adds latency beyond the slowest of the three (detection fails open to "new").
    const [token, fromResult, composeType] = await Promise.all([
      getToken(cfg),
      fromAddress(item),
      detectComposeType(item),
    ]);
    from = fromResult;
    if (!from) throw new Error("from_unavailable");
    const sig = await fetchSignature(cfg, token, from, composeType || "new");
    const addresses = sig.addresses.map((a) => String(a).toLowerCase());
    // Defense in depth: server already authorized from_email; still require From in addresses.
    if (addresses.indexOf(from) === -1) throw new Error("from_not_user");
    // The guard already completed the event: never touch the message after that.
    if (isDone()) throw new Error("too_late");
    await setSignature(item, sig.html);
  } catch (e) {
    if (clearOnFailure && !isDone()) {
      await clearSignature(item);
    }
    throw e;
  }
}

function runSignatureEvent(event, options) {
  let done = false;
  let guard = null;
  const finish = () => {
    if (done) return;
    done = true;
    if (guard !== null) clearTimeout(guard);
    try {
      event.completed();
    } catch (e) {
      log("complete_failed");
    }
  };
  guard = setTimeout(() => {
    log("guard_timeout");
    finish();
  }, GUARD_MS);
  let work;
  try {
    work = insertSignature(() => done, options);
  } catch (e) {
    work = Promise.reject(e);
  }
  work.then(
    () => {
      log("inserted");
      finish();
    },
    (e) => {
      const code = e && /^[a-z0-9_]{1,40}$/.test(e.message || "") ? e.message : "error";
      log(code);
      finish();
    }
  );
}

function onNewMessageComposeHandler(event) {
  runSignatureEvent(event, { clearOnFailure: false });
}

function onMessageFromChangedHandler(event) {
  // Switching From away from an authorized mailbox must not leave the previous signature.
  runSignatureEvent(event, { clearOnFailure: true });
}

// Register for every host: globalThis/window (mobile WebView lookups), top-level associate
// (classic Outlook on Windows JS-only runtime), and again inside Office.onReady (web / mobile).
// Kick off onReady immediately so nested app auth is ready before the first compose.
exposeComposeHandler();
associateComposeHandler();
ensureOfficeReady();
