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
  { type: "divider_legal", label: "Divider & legal", hint: "Line + disclaimer" },
];

export const MERGE_EMPLOYEE = [
  { key: "display_name", label: "Name" },
  { key: "title", label: "Title" },
  { key: "email", label: "Email" },
  { key: "phone", label: "Phone" },
  { key: "mobile", label: "Mobile" },
  { key: "department", label: "Department" },
  { key: "photo_url", label: "Headshot URL" },
];

export const MERGE_BRAND = [
  { key: "brand.name", label: "Brand name" },
  { key: "brand.primary_color", label: "Primary color" },
  { key: "brand.accent_color", label: "Accent color" },
  { key: "brand.website_url", label: "Website" },
  { key: "brand.logo_url", label: "Logo URL" },
  { key: "cta_label", label: "CTA label" },
  { key: "cta_url", label: "CTA URL" },
];

export const SAMPLE_EMPLOYEE = {
  id: null,
  email: "alex.sample@example.com",
  display_name: "Alex Sample",
  title: "Solutions Consultant",
  phone: "+1 555 0100",
  mobile: "+1 555 0101",
  department: "Customer Success",
  photo_url: "",
  missing_fields: [],
};