// Settings › Sign-in & hosting. Read-only status; these settings live on the server.
import { $, api, el } from "./common.js";
import { pageHead, row, section } from "./ui.js";

let ctx = null;
let generation = 0;

const item = (title, detail, label, kind = "") => ({ title, detail, label, kind });

// Pure: turns status the console already has into rows. Never includes credentials.
export function accessSections({ state, dirStatus }, { config, providers, origin, signedInAs }) {
  const names = (config?.providers || []).map((p) => p.label).join(", ");
  const signin = [
    state.sso
      ? item("Admin sign-in", names || "Configured on the server.", "On", "ok")
      : item("Admin sign-in", "Configure Microsoft or Google sign-in on the server. See docs/setup.md.", "Off"),
    item(
      "This session",
      signedInAs || "Not signed in.",
      signedInAs ? "Admin sign-in" : "None",
      signedInAs ? "ok" : "",
    ),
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
  const signedInAs = $("#whoamiName").textContent;
  const sections = accessSections(ctx.read(), { config, providers, origin: location.origin, signedInAs });
  root.replaceChildren(head, ...sections.map(([title, items]) => {
    const list = el("div", "", "rows");
    list.append(...items.map((i) => row(i.title, i.detail, el("span", i.label, `badge ${i.kind}`.trim()))));
    const aside = title === "Directory connections"
      ? el("a", "Connect or sync directory", "link", { href: "/#connect" })
      : null;
    return section(title, aside, list);
  }));
}
