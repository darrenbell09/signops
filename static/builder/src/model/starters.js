/** Curated starter layouts (visual_json v1). */
export const STARTER_LAYOUTS = [
  {
    id: "classic",
    name: "Classic Logo + Details",
    default: true,
    thumb: "classic",
    doc: {
      version: 1,
      root: ["logo", "gap", "identity", "contact", "social"],
      blocks: {
        logo: { type: "logo", external_only: false, props: {} },
        gap: { type: "divider_legal", external_only: false, props: { show_divider: false, external_only_legal: false } },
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
        cta: { type: "cta", external_only: true, props: { label: "{{cta_label}}", url: "{{cta_url}}" } },
      },
    },
  },
  {
    id: "legal-heavy",
    name: "Legal & Compliance Heavy",
    thumb: "legal",
    doc: {
      version: 1,
      root: ["identity", "contact", "divider", "legal"],
      blocks: {
        identity: { type: "identity", external_only: false, props: {} },
        contact: { type: "contact", external_only: false, props: { fields: ["email", "phone", "department"] } },
        divider: { type: "divider_legal", external_only: false, props: { show_divider: true, external_only_legal: false } },
        legal: { type: "divider_legal", external_only: false, props: { show_divider: false, external_only_legal: true } },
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
        cta: { type: "cta", external_only: false, props: { label: "{{cta_label}}", url: "{{cta_url}}" } },
      },
    },
  },
];

export const BLANK_RAW = { id: "blank", name: "Start Blank → Raw HTML", thumb: "blank" };