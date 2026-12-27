/** Resolve {{merge}} tokens for preview (employee + brand kit summary). */
const TOKEN = /\{\{([a-zA-Z0-9_.]+)\}\}/g;

export function mergeContext(employee, brandKitSummary, templateExtras = {}) {
  const brand = brandKitSummary || {};
  return {
    display_name: employee?.display_name || "Alex Sample",
    title: employee?.title || "Solutions Consultant",
    email: employee?.email || "alex.sample@example.com",
    phone: employee?.phone || "",
    mobile: employee?.mobile || "",
    department: employee?.department || "",
    photo_url: employee?.photo_url || "",
    "brand.name": brand.name || "Acme Corp",
    "brand.primary_color": brand.primary_color || "#0F766E",
    "brand.accent_color": brand.accent_color || "#115E59",
    "brand.website_url": brand.website_url || "https://example.com",
    "brand.logo_url": brand.logo_url || "/static/mark.svg",
    cta_label: templateExtras.cta_label || "Book a demo",
    cta_url: templateExtras.cta_url || "https://example.com/demo",
  };
}

export function applyMerge(text, ctx) {
  if (!text) return "";
  return String(text).replace(TOKEN, (_, key) => (ctx[key] !== undefined && ctx[key] !== null ? String(ctx[key]) : `{{${key}}}`));
}

export function employeeMissingFields(employee, fields = ["email", "display_name"]) {
  if (!employee) return [];
  const miss = [];
  for (const f of fields) {
    if (!employee[f]) miss.push(f);
  }
  return miss;
}