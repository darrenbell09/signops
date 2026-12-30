export const BLOCK_TYPES = [
  "identity",
  "columns",
  "logo",
  "contact",
  "social",
  "cta",
  "divider_legal",
];

export const PALETTE = [
  { type: "identity", label: "Identity", hint: "Name & title" },
  { type: "columns", label: "Columns", hint: "Two-column layout" },
  { type: "logo", label: "Logo", hint: "Company logo" },
  { type: "contact", label: "Contact", hint: "Email & phone" },
  { type: "social", label: "Social", hint: "Linked icons" },
  { type: "cta", label: "CTA", hint: "Promo button" },
  { type: "divider_legal", label: "Legal notice", hint: "The active legal notice" },
];

/** Exact server MERGE_TOKENS allowlist (app/visual.py) — chips must match or save 422s. */
export const MERGE_EMPLOYEE = [
  { key: "display_name", label: "Name" },
  { key: "first_name", label: "First name" },
  { key: "last_name", label: "Last name" },
  { key: "job_title", label: "Title" },
  { key: "email", label: "Email" },
  { key: "phone", label: "Phone" },
  { key: "mobile", label: "Mobile" },
  { key: "department", label: "Department" },
  { key: "office", label: "Office" },
  { key: "company", label: "Company" },
  { key: "photo_url", label: "Headshot URL" },
  { key: "linkedin_url", label: "LinkedIn URL" },
  { key: "x_url", label: "X URL" },
];

export const MERGE_BRAND = [
  { key: "brand_name", label: "Brand name" },
  { key: "primary_color", label: "Primary color" },
  { key: "accent_color", label: "Accent color" },
  { key: "font_stack", label: "Font stack" },
  { key: "website_url", label: "Website" },
  { key: "logo_url", label: "Logo URL" },
  { key: "cta_label", label: "CTA label" },
  { key: "cta_url", label: "CTA URL" },
];

export const SAMPLE_EMPLOYEE = {
  id: null,
  email: "alex.sample@example.com",
  display_name: "Alex Sample",
  first_name: "Alex",
  last_name: "Sample",
  job_title: "Solutions Consultant",
  phone: "+1 555 0100",
  mobile: "+1 555 0101",
  department: "Customer Success",
  office: "",
  company: "Acme Corp",
  photo_url: "",
  linkedin_url: "",
  x_url: "",
  missing_fields: [],
};

export const SOCIAL_PLATFORMS = { linkedin: "LinkedIn", x: "X", website: "Website" };

export function blockLabel(type) {
  return PALETTE.find((item) => item.type === type)?.label || type;
}
