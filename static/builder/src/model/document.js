import { newBlockId } from "./validate.js";
import { STARTER_LAYOUTS } from "./starters.js";

function cloneDoc(doc) {
  return JSON.parse(JSON.stringify(doc));
}

export function defaultDocument() {
  return cloneDoc(STARTER_LAYOUTS.find((s) => s.default).doc);
}

export { cloneDoc };

export function addBlock(doc, type) {
  const id = newBlockId(doc.blocks);
  const block = defaultBlock(type);
  const next = cloneDoc(doc);
  next.blocks[id] = block;
  if (type !== "columns") next.root = [...next.root, id];
  else {
    const c1 = newBlockId(next.blocks);
    next.blocks[c1] = defaultBlock("identity");
    const c2 = newBlockId(next.blocks);
    next.blocks[c2] = defaultBlock("contact");
    block.props = { columns: [{ children: [c1] }, { children: [c2] }] };
    next.blocks[id] = block;
    next.root = [...next.root, id];
  }
  return next;
}

function defaultBlock(type) {
  const base = { external_only: false, props: {} };
  switch (type) {
    case "identity":
      return { type: "identity", ...base };
    case "logo":
      return { type: "logo", ...base, props: {} };
    case "contact":
      return { type: "contact", ...base, props: { fields: ["email", "phone"] } };
    case "social":
      return { type: "social", ...base, props: { linkedin: true, x: false, website: true } };
    case "cta":
      return { type: "cta", external_only: true, props: { label: "Learn more", url: "{{website_url}}" } };
    case "divider_legal":
      return { type: "divider_legal", ...base, props: { show_divider: true, external_only_legal: false } };
    case "columns":
      return { type: "columns", ...base, props: { columns: [{ children: [] }, { children: [] }] } };
    default:
      return { type: "identity", ...base };
  }
}

export function updateBlock(doc, blockId, patch) {
  const next = cloneDoc(doc);
  next.blocks[blockId] = { ...next.blocks[blockId], ...patch, props: { ...next.blocks[blockId].props, ...(patch.props || {}) } };
  return next;
}

export function deleteBlock(doc, blockId) {
  const next = cloneDoc(doc);
  delete next.blocks[blockId];
  next.root = next.root.filter((id) => id !== blockId);
  for (const b of Object.values(next.blocks)) {
    if (b.type === "columns") {
      b.props.columns = b.props.columns.map((col) => ({
        children: col.children.filter((id) => id !== blockId),
      }));
    }
  }
  return next;
}