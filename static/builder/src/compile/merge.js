/** Resolve {{merge}} tokens for preview (employee + brand kit summary). */
const TOKEN = /\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}/g;

export function mergeContext(employee, brandKitSummary, templateExtras = {}) {
  const brand = brandKitSummary || {};
  const first = employee?.first_name || "";
  const last = employee?.last_name || "";
  const display =
    employee?.display_name ||
    [first, last].filter(Boolean).join(" ") ||
    "Alex Sample";
  return {
    first_name: first || "Alex",
    last_name: last || "Sample",
    display_name: display,
    job_title: employee?.job_title || "Solutions Consultant",
    email: employee?.email || "alex.sample@example.com",
    phone: employee?.phone || "",
    mobile: employee?.mobile || "",
    department: employee?.department || "",
    office: employee?.office || "",
    company: employee?.company || brand.name || "Acme Corp",
    photo_url: employee?.photo_url || "",
    linkedin_url: employee?.linkedin_url || "",
    x_url: employee?.x_url || "",
    brand_name: brand.name || "Acme Corp",
    primary_color: brand.primary_color || "#0F766E",
    accent_color: brand.accent_color || "#115E59",
    font_stack: brand.font_stack || "Arial, Helvetica, sans-serif",
    website_url: brand.website_url || "https://example.com",
    logo_url: brand.logo_url || "/static/logo.svg",
    cta_label: templateExtras.cta_label || "Book a demo",
    cta_url: templateExtras.cta_url || "https://example.com/demo",
  };
}

export function applyMerge(text, ctx) {
  if (!text) return "";
  return String(text).replace(TOKEN, (_, key) =>
    ctx[key] !== undefined && ctx[key] !== null ? String(ctx[key]) : `{{${key}}}`
  );
}

export function employeeMissingFields(employee, fields = ["email", "display_name"]) {
  if (!employee) return [];
  const miss = [];
  for (const f of fields) {
    if (f === "display_name" && (employee.first_name || employee.last_name)) continue;
    if (!employee[f]) miss.push(f);
  }
  return miss;
}
