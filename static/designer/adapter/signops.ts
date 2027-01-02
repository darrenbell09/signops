// SignOps host integration, copied to src/signops.ts when the designer is built.
import { newId } from "./model/ids.ts";
import { rowFromBlocks } from "./model/layout.ts";
import { createBlock } from "./model/ops.ts";
import { cloneDocument } from "./model/parse.ts";
import { LAYOUT_PRESETS } from "./model/presets.ts";
import { STARTERS } from "./model/starters.ts";
import { defaultStyle } from "./model/style.ts";
import { mergeText } from "./model/tokens.ts";
import type { Block, BlockType, BrandKit, LayoutRow, Person, SignatureDocument, SocialItem } from "./model/types.ts";

export type HostOptions = {
  name?: string;
  useTemplateCta?: boolean;
  onChange?: (json: string) => void;
  onUpload?: (file: File) => Promise<string>;
  confirmReplace?: () => Promise<boolean>;
};

// Existing SignOps signatures compile at 480px when a document has no width.
export const TABLE_WIDTH = 480;
export const CONTACT_FIELDS = ["email", "phone", "mobile", "website_url", "office", "company", "department", "job_title"];
const HOST_LINK_TOKENS = new Set(["website_url", "linkedin_url", "x_url", "cta_url"]);
const SHORT: Record<string, string> = { email: "E", phone: "T", mobile: "M", website_url: "W", office: "Office", company: "Company", department: "Dept", job_title: "Title" };
const FULL: Record<string, string> = { email: "Email", phone: "Phone", mobile: "Mobile", website_url: "Web", office: "Office", company: "Company", department: "Department", job_title: "Title" };

export function contactLabel(field: string, style: string): string {
  const label = style === "short" ? SHORT[field] : style === "full" ? FULL[field] : "";
  return label ? `${label}: ` : "";
}

export function externalOnly(raw: Record<string, unknown>): { external_only?: boolean } {
  return raw.external_only === true ? { external_only: true } : {};
}

// Mirrors joined_text() in app/visual_v2_html.py.
export function joinedText(content: string, person: Person, brand: BrandKit): string {
  const parts = content.trim().split(/(\s*[·•|/,–—-]\s*)/);
  const fields = parts.filter((_, i) => i % 2 === 0);
  if (fields.length < 2 || !fields.every((f) => /^\{\{\s*[a-z_][a-z0-9_]*\s*\}\}$/.test(f.trim()))) {
    return mergeText(content, person, brand).trim();
  }
  let out = "";
  fields.forEach((field, i) => {
    const value = mergeText(field, person, brand).trim();
    if (value) out += (out ? parts[2 * i - 1] : "") + value;
  });
  return out;
}

export function hasBlocks(rows: LayoutRow[]): boolean {
  return rows.some((row) => row.columns.some((column) => column.blocks.length > 0));
}

function demoImage(src: string): boolean {
  return src.startsWith("./assets/") || src.startsWith("assets/") || src.startsWith("/static/designer/assets/");
}

// Designer demo art is served from the vendored static tree. The server copies it into
// uploaded /assets/ files when the signature is saved.
export function hostedSample(src: string): string {
  const raw = (src || "").trim();
  if (raw.startsWith("/static/designer/assets/")) return raw;
  if (raw.startsWith("./assets/")) return `/static/designer/assets/${raw.slice("./assets/".length)}`;
  if (raw.startsWith("assets/")) return `/static/designer/assets/${raw.slice("assets/".length)}`;
  return raw;
}

function hostSocial(item: SocialItem): SocialItem {
  if (item.link.kind === "token" && !HOST_LINK_TOKENS.has(item.link.token)) {
    return { ...item, link: { kind: "url", url: "" } };
  }
  return item;
}

export function newBlock(type: BlockType, host: HostOptions): Block {
  const block = createBlock(type);
  if (block.type === "legal") return { ...block, content: "" };
  if (block.type === "logo") return { ...block, width: 120 };
  if (block.type === "banner" && host.useTemplateCta) return { ...block, label: "{{cta_label}}", href: "{{cta_url}}" };
  return block;
}

function hostBlock(block: Block, host: HostOptions): Block {
  const id = newId();
  if (block.type === "legal") return { ...block, id, content: "" };
  if (block.type === "logo") {
    const width = Math.min(240, Math.max(40, block.width));
    if (block.source === "custom" && demoImage(block.src)) {
      return { ...block, id, width, src: hostedSample(block.src) };
    }
    return { ...block, id, width };
  }
  if (block.type === "photo" && block.source === "custom" && demoImage(block.src)) {
    return { ...block, id, src: hostedSample(block.src) };
  }
  if (block.type === "banner") {
    const imageUrl = demoImage(block.imageUrl) ? hostedSample(block.imageUrl) : block.imageUrl;
    const next = { ...block, id, imageUrl };
    if (host.useTemplateCta) return { ...next, label: "{{cta_label}}", href: "{{cta_url}}" };
    return next;
  }
  if (block.type === "social") return { ...block, id, networks: block.networks.map(hostSocial) };
  return { ...block, id };
}

// Every non-blank gallery layout carries one legal notice block.
export function hostRows(rows: LayoutRow[], host: HostOptions): LayoutRow[] {
  if (!hasBlocks(rows)) return rows;
  let legal = false;
  const out = rows.map((row) => ({
    ...row,
    id: newId("row"),
    columns: row.columns.map((column) => ({
      ...column,
      id: newId("col"),
      blocks: column.blocks.map((block): Block => {
        if (block.type === "legal") legal = true;
        return hostBlock(block, host);
      }),
    })),
  }));
  if (!legal) {
    const block = newBlock("legal", host);
    out.push(rowFromBlocks([{ ...block, style: defaultStyle({ color: "muted", fontSize: 11 }) }]));
  }
  return out;
}

export function hostStarter(doc: SignatureDocument, host: HostOptions): SignatureDocument {
  const next = cloneDocument(doc);
  return {
    ...next,
    name: host.name ?? next.name,
    width: next.width || TABLE_WIDTH,
    newMessage: hostRows(next.newMessage, host),
    reply: hostRows(next.reply, host),
  };
}

// Gallery documents as the host receives them (used by the SignOps test suite).
export function galleryDocuments(host: HostOptions = {}): SignatureDocument[] {
  const base = STARTERS[0]?.document;
  if (!base) return [];
  const presets = LAYOUT_PRESETS.filter((p) => p.id !== "blank").map((p) => hostStarter({ ...base, name: p.name, newMessage: p.rows() }, host));
  return [...presets, ...STARTERS.filter((s) => s.id !== "blank").map((s) => hostStarter(s.document, host))];
}

// Shortcuts apply only while the editor is on screen and the user is working in it.
// Re-rendering drops focus to <body>, so the last place the user interacted decides then.
export function keyScope(wrap: HTMLElement): { owns: (event: KeyboardEvent) => boolean; stop: () => void } {
  let inside = false;
  const track = (event: Event) => {
    if (event.target instanceof Node && event.target !== document.body) inside = wrap.contains(event.target);
  };
  document.addEventListener("pointerdown", track, true);
  document.addEventListener("focusin", track, true);
  return {
    owns(event) {
      if (!wrap.isConnected || wrap.getClientRects().length === 0 || document.querySelector("dialog[open]")) return false;
      const target = event.target;
      if (target instanceof Node && wrap.contains(target)) return true;
      return inside && (target === document.body || target === document.documentElement);
    },
    stop() {
      document.removeEventListener("pointerdown", track, true);
      document.removeEventListener("focusin", track, true);
    },
  };
}

export function sameDesign(a: SignatureDocument, b: SignatureDocument): boolean {
  return JSON.stringify([a.newMessage, a.reply]) === JSON.stringify([b.newMessage, b.reply]);
}
