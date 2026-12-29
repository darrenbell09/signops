// Small layout pieces shared by the redesigned screens.
import { el } from "./common.js";

export function pageHead(title, lede, ...actions) {
  const head = el("div", "", "page-head");
  const titles = el("div");
  titles.append(el("h1", title), el("p", lede, "lede"));
  head.append(titles);
  if (actions.length) {
    const right = el("div", "", "head-actions");
    right.append(...actions);
    head.append(right);
  }
  return head;
}

export function section(title, aside, body) {
  const sec = el("section", "", "block");
  const head = el("div", "", "section-head");
  head.append(el("h2", title));
  if (aside) head.append(aside);
  sec.append(head, body);
  return sec;
}

export function row(title, detail, end) {
  const r = el("div", "", "row");
  const text = el("div", "", "row-text");
  text.append(el("span", title));
  if (detail) text.append(el("span", detail, "meta"));
  r.append(text, end);
  return r;
}

export function facts(pairs) {
  const list = el("dl", "", "facts");
  for (const [k, v] of pairs) list.append(el("dt", k), el("dd", v));
  return list;
}
