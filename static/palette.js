// ⌘K command palette. Commands only navigate; labels are untrusted text.
import { $, button, el } from "./common.js";

const LIMIT = 40;

export function filterCommands(commands, query) {
  const words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return commands.filter((c) => !c.searchOnly).slice(0, LIMIT);
  const text = (c) => `${c.label} ${c.group} ${c.keywords || ""}`.toLowerCase();
  const rank = (c) => (c.label.toLowerCase().startsWith(words[0]) ? 0 : 1);
  return commands
    .filter((c) => words.every((w) => text(c).includes(w)))
    .sort((a, b) => rank(a) - rank(b))
    .slice(0, LIMIT);
}

export function stepIndex(index, delta, length) {
  return length ? (index + delta + length) % length : 0;
}

let close = () => {};
export function closePalette() {
  close();
}

// getCommands returns [] while the console is locked. The native dialog returns focus on close.
export function initPalette(getCommands) {
  const launch = $("#paletteLaunch");
  const keys = $("#paletteLaunchKeys");
  if (keys) {
    const mac = /Mac|iPhone|iPad|iPod/i.test(navigator.platform || "")
      || /Mac OS/i.test(navigator.userAgent || "");
    keys.textContent = mac ? "⌘K" : "Ctrl K";
  }
  const dlg = el("dialog", "", "palette", { "aria-label": "Command palette" });
  const input = el("input", "", "palette-input", {
    type: "text", placeholder: "Jump to a screen, signature or person…", autocomplete: "off", spellcheck: "false",
    role: "combobox", "aria-expanded": "true", "aria-controls": "paletteList", "aria-label": "Search commands",
  });
  const list = el("div", "", "palette-list", { id: "paletteList", role: "listbox", "aria-label": "Commands" });
  dlg.append(input, list, el("div", "↑↓ to move · Enter to open · Esc to close", "palette-foot"));
  document.body.append(dlg);

  let commands = [];
  let shown = [];
  let index = 0;

  function select(next) {
    index = next;
    [...list.children].forEach((node, i) => {
      if (!shown.length) return;
      node.setAttribute("aria-selected", String(i === index));
      if (i === index) {
        input.setAttribute("aria-activedescendant", node.id);
        node.scrollIntoView({ block: "nearest" });
      }
    });
  }

  function run(cmd) {
    if (!cmd) return;
    dlg.close();
    cmd.run();
  }

  function render() {
    shown = filterCommands(commands, input.value);
    input.removeAttribute("aria-activedescendant");
    list.replaceChildren(...shown.map((cmd, i) => {
      const item = button("", "palette-item", () => run(cmd), { id: `paletteItem${i}`, role: "option", tabindex: "-1" });
      item.append(el("span", cmd.label, "palette-label"), el("span", cmd.group, "palette-group"));
      item.addEventListener("mousemove", () => { if (index !== i) select(i); });
      return item;
    }));
    if (!shown.length) list.append(el("p", "No matches.", "palette-empty"));
    select(0);
  }

  function open() {
    if (document.querySelector("dialog[open]")) return;
    commands = getCommands();
    if (!commands.length) return;
    input.value = "";
    dlg.showModal();
    render();
    input.focus();
  }

  close = () => {
    commands = [];
    shown = [];
    list.replaceChildren();
    if (dlg.open) dlg.close();
  };
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  input.addEventListener("input", render);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      select(stepIndex(index, e.key === "ArrowDown" ? 1 : -1, shown.length));
    } else if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      run(shown[index]);
    }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (dlg.open) dlg.close();
      else open();
    }
  });
  launch.addEventListener("click", open);
  if (!/Mac|iPhone|iPad/.test(navigator.platform || "")) $("kbd", launch).textContent = "Ctrl K";
}
