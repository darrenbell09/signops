// Section navigation for /directory. Navigation only; directory.js keeps its own auth.
import { $, $$, el } from "./common.js";
import { moveIndicator, routeFromHash } from "./shell.js";

export function sectionFromHash(hash, available) {
  const name = routeFromHash(hash === "#serverRuleGoogle" ? "#serverRule" : hash, available);
  return name || available[0];
}

let wired = false;

// Called after each successful load.
export function initSections() {
  document.body.classList.add("is-ready");
  if (!wired) {
    wired = true;
    window.addEventListener("hashchange", showSection);
    window.addEventListener("resize", () => $$(".subnav").forEach(moveIndicator));
  }
  showSection();
  $$(".subnav").forEach(moveIndicator);
}

function showSection() {
  const nav = $("[data-sections]");
  const links = $$("a", nav);
  const panel = (a) => document.getElementById(a.hash.slice(1));
  for (const a of links) a.hidden = panel(a).hidden;
  const shown = links.filter((a) => !a.hidden);
  const current = sectionFromHash(location.hash, shown.map((a) => a.hash.slice(1)));
  for (const a of links) {
    const on = a.hash === `#${current}`;
    panel(a).classList.toggle("active", on);
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  const home = (current === "sync" || current === "connect") ? "/#people" : "/#rollout";
  for (const a of $$(".console-nav a")) a.classList.toggle("active", a.getAttribute("href") === home);
  nav.hidden = false;
  moveIndicator(nav);
}

export function emptyRow(body, text) {
  const row = el("tr");
  row.append(el("td", text, "meta", { colspan: body.closest("table").tHead.rows[0].cells.length }));
  body.append(row);
}
