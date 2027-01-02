// Pure helpers for the designer host: API payloads, canvas data and document checks.

// Same person the server uses for previews (SAMPLE_PERSON in app/main.py).
// Fixed sample person for canvas previews when no employee is selected.
// Labelled "sample data" in the host UI; keep in sync with app.main.SAMPLE_PERSON.
export const SAMPLE = {
  email: "julia@brightharbor.example", first_name: "Julia", last_name: "Tan", job_title: "Head of Partnerships",
  department: "Partnerships", phone: "+1 555 010 0142", mobile: "+1 555 010 0143",
  linkedin_url: "https://www.linkedin.com/in/example", x_url: "https://x.com/example",
  company: "Bright Harbor", photo_url: "/static/designer/assets/people/julia-tan.jpg",
};
const FIELDS = ["first_name", "last_name", "job_title", "email", "phone", "mobile", "department", "office",
  "company", "photo_url", "linkedin_url", "x_url"];

export function blankSchema2() {
  const tree = (id) => [{ id, columns: [{ id: `${id}_c`, width: 100, blocks: [] }] }];
  return {
    schemaVersion: 2, id: "sig", name: "Signature",
    darkMode: { text: "", muted: "", link: "", icon: "" },
    newMessage: tree("new"), reply: tree("reply"),
  };
}

// The server migrates stored designs, so anything else here is unreadable.
export function readDesign(raw) {
  if (!raw) return null;
  const doc = JSON.parse(raw);
  if (doc?.schemaVersion !== 2) throw new Error("this template's stored design can't be read");
  return doc;
}

// Keep in sync with signops-designer PLACEHOLDER_NAMES / isPlaceholderName.
const PLACEHOLDER_NAMES = new Set(
  ["", "new template", "signature", "untitled", "untitled signature"].map((n) => n.trim().toLowerCase()),
);

// Prefer the designer's renamed doc.name when it is a real, API-safe name (≤200).
export function nameFromVisualDoc(tpl, json) {
  let doc = null;
  try {
    doc = typeof json === "string" ? JSON.parse(json) : json;
  } catch {
    return tpl.name;
  }
  const next = String(doc?.name || "").trim().slice(0, 200);
  if (!next || PLACEHOLDER_NAMES.has(next.toLowerCase())) return tpl.name;
  return next;
}

// Visual saves carry JSON only. The server compiles the HTML that is sent.
export function visualPayload(tpl, json, extra = {}) {
  return {
    name: nameFromVisualDoc(tpl, json),
    editor_mode: "visual",
    visual_json: json,
    html_body: null,
    compact_html: null,
    ...extra,
  };
}

export function detachPayload(extra = {}) {
  return { ...extra, editor_mode: "raw_html", confirm_detach: true };
}

export function rawPayload(tpl, html) {
  return { name: tpl.name, editor_mode: "raw_html", html_body: html };
}

export function previewPayload(tpl, body, view) {
  return {
    name: tpl.name, cta_label: tpl.cta_label || "", cta_url: tpl.cta_url || "",
    legal_notice_id: tpl.legal_notice_id ?? null,
    include_legal: !tpl.id || tpl.legal_notice_id != null, brand_kit_id: tpl.brand_kit_id ?? null,
    compact_reply_enabled: !!tpl.compact_reply_enabled, compact_include_legal: !!tpl.compact_include_legal,
    employee_id: view.employeeId || null, audience: view.audience, variant: view.variant, ...body,
  };
}

export function designKey(json) {
  const doc = JSON.parse(json);
  return JSON.stringify([doc.newMessage, doc.reply, doc.darkMode || null, doc.width || null]);
}

function blocks(rows) {
  return rows.flatMap((row) => row.columns.flatMap((col) => col.blocks));
}

function hasLegal(rows, reply) {
  const shown = (n) => !n.external_only && !(reply && n.visibility?.hideOnReply);
  return rows.some((row) => shown(row) && blocks([row]).some((b) => b.type === "legal" && shown(b)));
}

export function legalWarning(doc, tpl, notice) {
  if (!notice || !blocks(doc.newMessage).length) return "";
  if (!hasLegal(doc.newMessage, false)) return "This design has no Legal block for every recipient, so the legal notice may be left out.";
  const reply = blocks(doc.reply).length ? doc.reply : doc.newMessage;
  if (tpl.compact_reply_enabled && tpl.compact_include_legal && !hasLegal(reply, true)) {
    return "The reply layout has no Legal block, so replies may leave out the legal notice.";
  }
  return "";
}

export function noticeFor(tpl, notices) {
  const active = notices.filter((n) => n.is_active);
  if (tpl.id) return active.find((n) => n.id === tpl.legal_notice_id) || null;
  return active.reduce((best, n) => (!best || n.id > best.id ? n : best), null);
}

// Plain text for the canvas only; the designer escapes it again.
export function plainText(html) {
  const named = { amp: "&", lt: "<", gt: ">", quot: '"', nbsp: " ", apos: "'" };
  return String(html || "").replace(/<[^>]*>/g, " ")
    .replace(/&(#\d+|#x[0-9a-f]+|[a-z]+);/gi, (all, code) => {
      if (code[0] !== "#") return named[code.toLowerCase()] ?? all;
      const n = code[1].toLowerCase() === "x" ? parseInt(code.slice(2), 16) : Number(code.slice(1));
      return n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : "";
    })
    .replace(/\s+/g, " ").trim();
}

export function assetSrc(asset) {
  if (!asset) return "";
  return asset.provider === "local" ? `/assets/${asset.provider_ref}` : asset.public_url || "";
}

export function canvasPerson(emp) {
  const e = emp || SAMPLE;
  const person = Object.fromEntries(FIELDS.map((f) => [f, e[f] || ""]));
  person.id = String(e.id || "sample");
  person.display_name = [person.first_name, person.last_name].filter(Boolean).join(" ") || e.display_name || person.email;
  person.website_url = "";
  // Host/canvas can tell sample data from a real licensed user.
  person.is_sample = !emp;
  return person;
}

export function canvasBrand({ tpl, org, kits, assets, emp, notice }) {
  const domain = (emp?.email || SAMPLE.email).split("@")[1]?.toLowerCase();
  const kit = kits.find((k) => k.id === emp?.brand_kit_id)
    || kits.find((k) => (k.email_domains || []).includes(domain))
    || kits.find((k) => k.id === tpl.brand_kit_id);
  const o = org || {};
  const name = kit ? kit.brand_name : o.name || "";
  const logoId = kit?.logo_asset_id ?? o.logo_asset_id;
  return {
    id: String(kit?.id || "org"), name, company: name,
    primary: kit?.primary_color || o.primary_color || "#0B3D2E",
    accent: kit?.accent_color || o.accent_color || "#C45C26",
    ink: "#344054", muted: "#667085",
    fontStack: kit?.font_stack || o.font_stack || "Arial, Helvetica, sans-serif",
    logoUrl: assetSrc(assets.find((a) => a.id === logoId)) || (emp ? "" : "/static/designer/assets/logos/bright-harbor.svg"),
    bannerUrl: emp ? "" : "/static/designer/assets/banners/bright-harbor.jpg",
    websiteUrl: (kit ? kit.website_url : o.website_url) || "",
    disclaimer: notice ? plainText(notice.body_html) : "Legal notice (none is active for this template)",
    // Dark preview plates the logo on a light background, matching compiled dark-mode CSS.
    logoDarkOnTransparent: Boolean(assetSrc(assets.find((a) => a.id === logoId))),
    ctaLabel: tpl.cta_label || "", ctaUrl: tpl.cta_url || "",
  };
}
