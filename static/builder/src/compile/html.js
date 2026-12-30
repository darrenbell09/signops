import { applyMerge, mergeContext } from "./merge.js";

const SOCIAL_BASE = "/static/builder/social";

function esc(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderBlock(block, doc, ctx, opts) {
  if (block.external_only && opts.audience === "internal") return "";
  const p = block.props || {};
  switch (block.type) {
    case "identity":
      return `<table cellpadding="0" cellspacing="0" role="presentation"><tr><td style="font-family:Arial,sans-serif;font-size:14px;line-height:1.4;color:#11181C;"><strong>${esc(applyMerge("{{display_name}}", ctx))}</strong><br/><span style="color:#4B5B60;">${esc(applyMerge("{{job_title}}", ctx))}</span></td></tr></table>`;
    case "logo": {
      const url = opts.forBody ? "{{logo_url}}" : applyMerge("{{logo_url}}", ctx);
      const site = applyMerge("{{website_url}}", ctx);
      const img = `<img src="${esc(url)}" alt="${esc(applyMerge("{{brand_name}}", ctx))}" ${opts.forBody ? 'width="180" height="60" ' : ""}style="display:block;border:0;max-width:180px;max-height:60px;height:auto;" />`;
      const inner = site.startsWith("https://") ? `<a href="${esc(site)}" style="text-decoration:none;">${img}</a>` : img;
      return `<table cellpadding="0" cellspacing="0" role="presentation"><tr><td>${inner}</td></tr></table>`;
    }
    case "contact": {
      const fields = p.fields || ["email", "phone"];
      const lines = fields
        .map((f) => {
          const val = applyMerge(`{{${f}}}`, ctx);
          if (!val || val.startsWith("{{")) return "";
          if (f === "email") return `<a href="mailto:${esc(val)}" style="color:#0F766E;text-decoration:none;">${esc(val)}</a>`;
          return esc(val);
        })
        .filter(Boolean);
      return `<table cellpadding="0" cellspacing="0" role="presentation"><tr><td style="font-family:Arial,sans-serif;font-size:13px;line-height:1.5;color:#11181C;">${lines.join("<br/>")}</td></tr></table>`;
    }
    case "social": {
      if (opts.forBody) {
        // Stored HTML needs absolute links, so the detachable body carries text links like the server compiler.
        const links = [["linkedin", "LinkedIn"], ["x", "X"], ["website", "Website"]].filter(([k]) => p[k])
          .map(([k, label]) => `<a href="{{${k}_url}}" style="color:#0F766E;text-decoration:none;font-family:Arial,sans-serif;font-size:12px;">${label}</a>`);
        return links.length ? `<table cellpadding="0" cellspacing="0" role="presentation"><tr><td>${links.join(" | ")}</td></tr></table>` : "";
      }
      const icons = [];
      if (p.linkedin) icons.push({ src: `${SOCIAL_BASE}/linkedin.png`, alt: "LinkedIn" });
      if (p.x) icons.push({ src: `${SOCIAL_BASE}/x.png`, alt: "X" });
      if (p.website) icons.push({ src: `${SOCIAL_BASE}/website.png`, alt: "Website" });
      const cells = icons
        .map(
          (i) =>
            `<td style="padding-right:6px;"><img src="${esc(i.src)}" width="20" height="20" alt="${esc(i.alt)}" style="display:block;border:0;" /></td>`
        )
        .join("");
      return icons.length
        ? `<table cellpadding="0" cellspacing="0" role="presentation"><tr>${cells}</tr></table>`
        : "";
    }
    case "cta": {
      const label = esc(applyMerge(p.label || "{{cta_label}}", ctx));
      const url = esc(applyMerge(p.url || "{{cta_url}}", ctx));
      return `<table cellpadding="0" cellspacing="0" role="presentation"><tr><td style="padding-top:8px;"><a href="${url}" style="background:#0F766E;color:#ffffff;font-family:Arial,sans-serif;font-size:13px;text-decoration:none;padding:8px 14px;border-radius:2px;display:inline-block;">${label}</a></td></tr></table>`;
    }
    case "divider_legal": {
      let out = "";
      if (p.show_divider) {
        out += `<table width="100%" cellpadding="0" cellspacing="0" role="presentation"><tr><td style="border-top:1px solid #D5DFE0;line-height:1px;font-size:1px;">&nbsp;</td></tr></table>`;
      }
      if (p.external_only_legal && opts.audience === "internal") return out;
      if (p.external_only_legal || !p.show_divider) {
        out += `<table cellpadding="0" cellspacing="0" role="presentation"><tr><td style="font-family:Arial,sans-serif;font-size:11px;line-height:1.4;color:#4B5B60;padding-top:6px;">${esc("Confidentiality notice (preview)")}</td></tr></table>`;
      }
      return out;
    }
    case "columns": {
      const cols = p.columns || [{ children: [] }, { children: [] }];
      const widths = ["55%", "45%"];
      const tds = cols.map((col, i) => {
        const inner = (col.children || [])
          .map((id) => renderBlock(doc.blocks[id], doc, ctx, opts))
          .filter(Boolean)
          .join('<table cellpadding="0" cellspacing="0" role="presentation"><tr><td height="6" style="line-height:6px;font-size:6px;">&nbsp;</td></tr></table>');
        return `<td width="${widths[i]}" valign="top" style="vertical-align:top;padding-right:8px;">${inner}</td>`;
      });
      return `<table width="100%" cellpadding="0" cellspacing="0" role="presentation"><tr>${tds.join("")}</tr></table>`;
    }
    default:
      return "";
  }
}

export function compileVisualHtml(doc, previewOpts) {
  const employee = previewOpts.employee;
  const ctx = mergeContext(employee, previewOpts.brandKitSummary, previewOpts.template);
  const opts = {
    audience: previewOpts.audience || "external",
    messageKind: previewOpts.messageKind || "new",
    narrow: previewOpts.narrow || false,
    forBody: !!previewOpts.forBody,
  };
  const parts = (doc.root || [])
    .map((id) => (doc.blocks[id] ? renderBlock(doc.blocks[id], doc, ctx, opts) : ""))
    .filter(Boolean);
  const body = parts.join(
    '<table cellpadding="0" cellspacing="0" role="presentation"><tr><td height="8" style="line-height:8px;font-size:8px;">&nbsp;</td></tr></table>'
  );
  const width = opts.narrow ? "360" : "580";
  if (!previewOpts.forBody) {
    return `<!DOCTYPE html><html><head><meta charset="utf-8"/></head><body style="margin:0;padding:24px;background:#fff;font-family:Arial,sans-serif;">${body}</body></html>`;
  }
  return `<!DOCTYPE html><html><head><meta charset="utf-8"/></head><body style="margin:0;padding:12px;background:#F4F6F6;"><table width="${width}" cellpadding="0" cellspacing="0" role="presentation" style="background:#ffffff;border:1px solid #D5DFE0;border-radius:2px;"><tr><td style="padding:16px;font-family:Arial,sans-serif;">${body}</td></tr></table></body></html>`;
}

export function compileVisualHtmlBody(doc, previewOpts) {
  const full = compileVisualHtml(doc, { ...previewOpts, forBody: true });
  const m = full.match(/<body[^>]*>([\s\S]*)<\/body>/i);
  return m ? m[1] : full;
}