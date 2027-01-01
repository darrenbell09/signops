// Settings › Sign-in & hosting. Read-only status; these settings live on the server.
import { $, api, el, hasToken } from "./common.js";
import { pageHead, row, section } from "./ui.js";

let ctx = null;
let generation = 0;

const item = (title, detail, label, kind = "") => ({ title, detail, label, kind });

// Pure: turns status the console already has into rows. Never includes credentials.
export function accessSections({ state, dirStatus }, { config, providers, origin, signedInAs }) {
  const names = (config?.providers || []).map((p) => p.label).join(", ");
  const signin = [
    state.sso
      ? item("IT sign-in", names || "Configured on the server.", "On", "ok")
      : item("IT sign-in", "Set SSO_PROVIDERS on the server. See docs/setup.md.", "Off"),
    !state.tokenConfigured
      ? item("Admin token", "SIGNOPS_ADMIN_TOKEN is not set.", "Not set")
      : state.tokenAccepted === false
        ? item("Admin token", "Set on the server but refused while IT sign-in is on.", "Refused")
        : item("Admin token", "Shared passphrase from SIGNOPS_ADMIN_TOKEN.", "Accepted", "ok"),
    item("This session", signedInAs || "Admin token, held in this tab's memory only.",
      !signedInAs ? "Admin token" : state.localSession ? "Email and password" : "IT sign-in"),
  ];
  const directories = (dirStatus?.providers || []).map((p) => item(p.label, "Read-only directory sync.",
    p.configured ? "Connected" : "Not connected", p.configured ? "ok" : ""));
  if (!directories.length) directories.push(item("Directory sync", "Status is unavailable.", "Unknown"));
  const secure = origin.startsWith("https://");
  const hosting = [
    item("Console address", origin, secure ? "HTTPS" : "HTTP", secure ? "ok" : "warn"),
    item("Asset storage", "Where uploaded images are kept.", providers?.assets || "Unknown"),
  ];
  return [["Sign-in", signin], ["Directory connections", directories], ["Hosting", hosting]];
}

export function initAccess(context) {
  ctx = context;
}

export function clearAccess() {
  generation += 1;
  $("#panel-access").replaceChildren();
}

export async function showAccess() {
  const mine = ++generation;
  const { state } = ctx.read();
  const root = $("#panel-access");
  const head = pageHead("Sign-in & hosting", "Read-only. Change these in the server configuration; see docs/setup.md.");
  root.replaceChildren(head, el("p", "Loading status…", "meta"));
  const [config, providers] = await Promise.all([
    state.sso ? api("/auth/config").catch(() => null) : null,
    api("/api/providers").catch(() => null),
  ]);
  if (mine !== generation) return;
  const signedInAs = hasToken() ? "" : $("#whoamiName").textContent;
  const sections = accessSections(ctx.read(), { config, providers, origin: location.origin, signedInAs });
  root.replaceChildren(head, ...sections.map(([title, items]) => {
    const list = el("div", "", "rows");
    list.append(...items.map((i) => row(i.title, i.detail, el("span", i.label, `badge ${i.kind}`.trim()))));
    const aside = title === "Directory connections"
      ? el("a", "Connect or sync directory", "link", { href: "/directory#connect" })
      : null;
    return section(title, aside, list);
  }));
}
