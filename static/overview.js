// Pure summaries of console state, shared by the dashboard and guided setup.

export function coverage(employees, templates) {
  const active = employees.filter((e) => e.active !== false);
  const ids = new Set(templates.map((t) => t.id));
  const fallback = templates.find((t) => t.is_default)?.id;
  const covered = active.filter((e) => ids.has(e.template_id ?? fallback)).length;
  return { active: active.length, covered };
}

export function allRules(rules) {
  return rules ? [...rules.group_rules, ...rules.ou_rules] : [];
}

export function directoryConnected(dirStatus) {
  return (dirStatus?.providers || []).some((p) => p.configured);
}

/** Configured identity provider for this tenant: "m365", "google", or "". */
export function tenantProvider(dirStatus) {
  const configured = (dirStatus?.providers || []).filter((p) => p.configured);
  return configured.length === 1 ? configured[0].provider || "" : "";
}

export function channelForProvider(channelId, provider) {
  if (provider === "m365") return channelId === "rolloutOutlook" || channelId === "rolloutServerRule";
  if (provider === "google") return channelId === "rolloutGmail" || channelId === "rolloutServerRuleGoogle";
  return false;
}

/** Single configured directory provider label, or null when none / ambiguous. */
export function primaryProvider(dirStatus) {
  const configured = (dirStatus?.providers || []).filter((p) => p.configured);
  if (configured.length !== 1) return configured[0] || null;
  return configured[0];
}

function runStamp(run) {
  return run?.finished_at || run?.started_at || "";
}

/** Single-tenant IdP for Directory sync: the configured provider, else newest last run. */
export function chosenDirectoryProvider(dirStatus) {
  const primary = primaryProvider(dirStatus);
  if (primary?.configured) return primary;
  const providers = dirStatus?.providers || [];
  const ranked = [...providers].sort((a, b) => {
    const aTs = Date.parse(runStamp(a.last_run) || "") || 0;
    const bTs = Date.parse(runStamp(b.last_run) || "") || 0;
    return bTs - aTs;
  });
  return ranked.find((p) => p.last_run) || ranked[0] || null;
}

export function providerLabel(dirStatus) {
  const p = primaryProvider(dirStatus);
  if (!p) return directoryConnected(dirStatus) ? "Directory" : "No directory";
  return p.label || ({ m365: "Microsoft 365", google: "Google Workspace" }[p.provider] || p.provider);
}

/** Mark a Recent runs row when it belongs to an IdP other than the chosen one. */
export function priorProviderNote(runProvider, currentProvider) {
  return currentProvider && runProvider && runProvider !== currentProvider
    ? " · previous provider"
    : "";
}

const CERT_UNREADABLE = /M365_CLIENT_CERT_PATH does not point to a readable file/i;

/** Directory sync pill/callout when credentials are incomplete despite "configured". */
export function providerAttention(provider) {
  const warnings = provider?.warnings || [];
  const certUnreadable = warnings.some((w) => CERT_UNREADABLE.test(String(w)));
  if (certUnreadable) {
    return { pillLabel: "Needs attention", pillKind: "warn", certUnreadable: true };
  }
  if (provider?.configured) {
    return { pillLabel: "Configured", pillKind: "ok", certUnreadable: false };
  }
  return { pillLabel: "Not configured", pillKind: "", certUnreadable: false };
}

export function deliveryChannels(channels) {
  const all = channels.filter((c) => c.delivers);
  return { live: all.filter((c) => c.kind === "ok").length, total: all.length };
}

function displayName(e) {
  const name = [e.first_name, e.last_name].filter(Boolean).join(" ").trim();
  return name || e.display_name || e.email || "Licensed user";
}

/**
 * Group active licensed users who need attention. Reasons match the Overview prototype:
 * missing fields, excluded by a rule (empty until the API exposes exclusions), not synced yet.
 */
export function coverageGaps(employees, templates) {
  const ids = new Set(templates.map((t) => t.id));
  const fallback = templates.find((t) => t.is_default)?.id;
  const hasTemplate = (e) => ids.has(e.template_id ?? fallback);
  const missingFields = [];
  const excluded = [];
  const notSynced = [];

  for (const e of employees.filter((emp) => emp.active !== false)) {
    const named = Boolean((e.first_name || e.last_name || e.display_name || "").trim());
    if (!hasTemplate(e)) {
      if (!e.external_id) notSynced.push(e);
      else missingFields.push(e);
      continue;
    }
    if (!named || !e.email) missingFields.push(e);
  }

  const groups = [
    {
      id: "fields",
      label: "Missing directory fields",
      action: "Review fields",
      route: "people",
      people: missingFields,
    },
    {
      id: "rule",
      label: "Excluded by a rule",
      action: "View rule",
      route: "rules",
      people: excluded,
    },
    {
      id: "sync",
      label: "Not synced yet",
      action: "Sync now",
      href: "/#sync",
      people: notSynced,
    },
  ];
  const total = groups.reduce((n, g) => n + g.people.length, 0);
  return { groups, total, displayName };
}

// Each item is derived from live data; nothing is stored.
export function checklist({ state, dirStatus, channels }) {
  const { active } = coverage(state.employees, state.templates);
  return [
    { id: "brand", title: "Add your brand and logo", done: !!state.org?.logo_asset_id, route: "assets", action: "Add logo" },
    { id: "people", title: "Add licensed users", done: active > 0, route: "people", action: "Add users" },
    { id: "directory", title: "Connect a directory", done: directoryConnected(dirStatus), route: "connect", action: "Connect directory" },
    { id: "template", title: "Choose a default signature", done: state.templates.some((t) => t.is_default), route: "signatures", action: "Open signatures" },
    { id: "legal", title: "Publish a legal notice", done: state.legal.some((n) => n.is_active), route: "legal", action: "Open legal notices" },
    { id: "deliver", title: "Enable a delivery channel", done: deliveryChannels(channels).live > 0, route: "rollout", action: "Open deploy" },
    { id: "signin", title: "Switch to admin sign-in", done: !!state.sso, route: "access", action: "View sign-in" },
  ];
}
