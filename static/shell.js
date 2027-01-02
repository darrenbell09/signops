// Console chrome: console-nav, sub-tabs and hash links. Navigation only; access is enforced by the API.
import { $, $$, el } from "./common.js";

// A hash selects a panel only when it names one that exists.
// serverRuleGoogle opens the Google notice tab on the server-rule panel, so its hash stays.
const HASH_ALIAS = { serverRuleGoogle: "serverRule", directory: "sync" };
const KEEP_HASH = new Set(["serverRuleGoogle"]);

function rawHash(hash) {
  return String(hash || "").replace(/^#\/?/, "");
}

export function routeFromHash(hash, known) {
  const raw = rawHash(hash);
  const name = HASH_ALIAS[raw] || raw;
  return known.includes(name) ? name : "";
}

// Deep links that pick a sub-view keep their hash. Other aliases rewrite to the panel.
export function hashForRoute(name, hash) {
  const raw = rawHash(hash);
  return KEEP_HASH.has(raw) && HASH_ALIAS[raw] === name ? raw : name;
}

export function knownRoutes() {
  return [...new Set($$("[data-tab]").filter((b) => !b.hidden).map((b) => b.dataset.tab))];
}

export function activeRoute() {
  return $(".panel.active")?.id.replace("panel-", "") || "";
}

export function showRoute(name) {
  let primary = name;
  for (const nav of $$("nav.subnav")) {
    const tabs = $$(".subtab", nav);
    const inside = tabs.some((b) => b.dataset.tab === name);
    nav.hidden = !inside;
    if (inside) primary = tabs[0].dataset.tab;
    for (const b of tabs) mark(b, b.dataset.tab === name);
    moveIndicator(nav);
  }
  for (const b of $$(".console-nav .tab")) mark(b, b.dataset.tab === primary);
  for (const panel of $$(".panel")) panel.classList.toggle("active", panel.id === `panel-${name}`);
  const keep = hashForRoute(name, location.hash);
  if (location.hash !== `#${keep}`) history.replaceState(null, "", `#${keep}`);
}

function mark(node, on) {
  node.classList.toggle("active", on);
  if (on) node.setAttribute("aria-current", "page");
  else node.removeAttribute("aria-current");
}

function goCanonical(go, name) {
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  go(name);
}

function setNavOpen(open) {
  const shell = $(".shell");
  const button = $("#navMenu");
  if (!shell || !button) return;
  shell.classList.toggle("nav-open", open);
  button.setAttribute("aria-expanded", String(open));
  if (open) {
    const top = $(".top")?.getBoundingClientRect().bottom || 0;
    shell.style.setProperty("--nav-panel-top", `${Math.max(0, Math.round(top))}px`);
  }
}

export function initShell(go) {
  const menu = $("#navMenu");
  if (menu) {
    menu.addEventListener("click", () => setNavOpen(!$(".shell").classList.contains("nav-open")));
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") setNavOpen(false);
    });
    window.addEventListener("resize", () => {
      if (window.innerWidth > 1024) setNavOpen(false);
    });
  }
  for (const b of $$("[data-tab]")) b.addEventListener("click", () => {
    setNavOpen(false);
    goCanonical(go, b.dataset.tab);
  });
  const follow = () => {
    const name = routeFromHash(location.hash, knownRoutes());
    if (name) go(name);
  };
  window.addEventListener("hashchange", follow);
  window.addEventListener("resize", () => $$(".subnav").forEach(moveIndicator));
  document.fonts?.ready.then(() => $$(".subnav").forEach(moveIndicator));
  follow();
  showRoute(activeRoute());
}

// Cosmetic: keeps empty forms out of view until the first successful load.
export function revealConsole(orgName) {
  document.body.classList.remove("is-locked");
  $(".console-nav").inert = false;
  $$(".subnav").forEach(moveIndicator);
  $("#orgName").textContent = orgName || "Company signatures";
}

// One command per destination; sub-tabs are labelled with their section.
export function routeCommands(go) {
  const seen = new Set();
  const out = [];
  for (const b of $$("[data-tab]")) {
    const name = b.dataset.tab;
    if (b.hidden || seen.has(name)) continue;
    seen.add(name);
    const section = b.closest(".subnav")?.getAttribute("aria-label");
    out.push({ label: b.textContent.trim(), group: section || "Go to", run: () => goCanonical(go, name) });
  }
  return out;
}

// Sliding indicator behind the active sub-tab. Layout can lag one frame after a
// hidden→shown switch, so measure after paint when the active tab has no width yet.
export function moveIndicator(nav) {
  const place = () => {
    const active = $(".subtab.active", nav);
    if (nav.hidden || !active || !active.offsetWidth) return false;
    let ink = $(".subnav-ink", nav);
    if (!ink) {
      ink = el("span", "", "subnav-ink", { "aria-hidden": "true" });
      nav.prepend(ink);
    }
    ink.style.width = `${active.offsetWidth}px`;
    ink.style.transform = `translateX(${active.offsetLeft}px)`;
    nav.classList.add("has-ink");
    return true;
  };
  if (place()) return;
  requestAnimationFrame(() => place());
}
