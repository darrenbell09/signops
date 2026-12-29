/** Curated starter layouts (visual_json v1). */
const LAYOUTS = [
  {
    id: "classic",
    name: "Classic Logo + Details",
    default: true,
    thumb: "classic",
    doc: {
      version: 1,
      root: ["logo", "identity", "contact", "social"],
      blocks: {
        logo: { type: "logo", external_only: false, props: {} },
        identity: { type: "identity", external_only: false, props: {} },
        contact: { type: "contact", external_only: false, props: { fields: ["email", "phone", "mobile"] } },
        social: { type: "social", external_only: false, props: { linkedin: true, x: false, website: true } },
      },
    },
  },
  {
    id: "headshot-rail",
    name: "Headshot + Vertical Brand Rail",
    thumb: "headshot",
    doc: {
      version: 1,
      root: ["cols"],
      blocks: {
        cols: {
          type: "columns",
          external_only: false,
          props: {
            columns: [
              { children: ["identity", "contact"] },
              { children: ["logo", "social"] },
            ],
          },
        },
        identity: { type: "identity", external_only: false, props: {} },
        contact: { type: "contact", external_only: false, props: { fields: ["email", "phone"] } },
        logo: { type: "logo", external_only: false, props: {} },
        social: { type: "social", external_only: false, props: { linkedin: true, x: true, website: true } },
      },
    },
  },
  {
    id: "compact",
    name: "Compact Reply/Forward",
    thumb: "compact",
    doc: {
      version: 1,
      root: ["identity", "contact"],
      blocks: {
        identity: { type: "identity", external_only: false, props: {} },
        contact: { type: "contact", external_only: false, props: { fields: ["email", "phone"] } },
      },
    },
  },
  {
    id: "minimal",
    name: "Minimal Text-Only",
    thumb: "minimal",
    doc: {
      version: 1,
      root: ["identity", "contact"],
      blocks: {
        identity: { type: "identity", external_only: false, props: {} },
        contact: { type: "contact", external_only: false, props: { fields: ["email"] } },
      },
    },
  },
  {
    id: "social-cta",
    name: "Social + Promo CTA",
    thumb: "cta",
    doc: {
      version: 1,
      root: ["identity", "contact", "social", "cta"],
      blocks: {
        identity: { type: "identity", external_only: false, props: {} },
        contact: { type: "contact", external_only: false, props: { fields: ["email", "phone", "mobile"] } },
        social: { type: "social", external_only: false, props: { linkedin: true, x: true, website: true } },
        cta: { type: "cta", external_only: true, props: { label: "Learn more", url: "{{website_url}}" } },
      },
    },
  },
  {
    id: "legal-heavy",
    name: "Legal & Compliance Heavy",
    thumb: "legal",
    doc: {
      version: 1,
      root: ["identity", "contact"],
      blocks: {
        identity: { type: "identity", external_only: false, props: {} },
        contact: { type: "contact", external_only: false, props: { fields: ["email", "phone", "department"] } },
      },
    },
  },
  {
    id: "executive",
    name: "Executive / Multi-Office",
    thumb: "exec",
    doc: {
      version: 1,
      root: ["cols"],
      blocks: {
        cols: {
          type: "columns",
          external_only: false,
          props: {
            columns: [{ children: ["logo", "identity"] }, { children: ["contact", "social", "cta"] }],
          },
        },
        logo: { type: "logo", external_only: false, props: {} },
        identity: { type: "identity", external_only: false, props: {} },
        contact: { type: "contact", external_only: false, props: { fields: ["email", "phone", "mobile", "department"] } },
        social: { type: "social", external_only: false, props: { linkedin: true, x: false, website: true } },
        cta: { type: "cta", external_only: false, props: { label: "Learn more", url: "{{website_url}}" } },
      },
    },
  },
];

// The server places the legal notice only where a divider_legal block sits.
export function hasLegalBlock(doc) {
  return Object.values(doc.blocks || {}).some((b) => b.type === "divider_legal");
}

export const STARTER_LAYOUTS = LAYOUTS.map((layout) => ({
  ...layout,
  doc: {
    ...layout.doc,
    root: [...layout.doc.root, "legal"],
    blocks: { ...layout.doc.blocks, legal: { type: "divider_legal", external_only: false, props: { show_divider: true } } },
  },
}));

export function blankDocument() {
  return { version: 1, root: [], blocks: {} };
}

// New CTA blocks reuse the call to action already set on the template.
export function withTemplateCta(doc, tpl, ids = Object.keys(doc.blocks)) {
  if (!tpl.cta_label || !tpl.cta_url) return doc;
  const blocks = { ...doc.blocks };
  for (const id of ids) {
    if (blocks[id]?.type === "cta") blocks[id] = { ...blocks[id], props: { ...blocks[id].props, label: "{{cta_label}}", url: "{{cta_url}}" } };
  }
  return { ...doc, blocks };
}
