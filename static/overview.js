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

export function deliveryChannels(channels) {
  const all = channels.filter((c) => c.delivers);
  return { live: all.filter((c) => c.kind === "ok").length, total: all.length };
}

// Each item is derived from live data; nothing is stored.
export function checklist({ state, dirStatus, channels }) {
  const { active } = coverage(state.employees, state.templates);
  return [
    { id: "brand", title: "Add your brand and logo", done: !!state.org?.logo_asset_id, route: "assets", action: "Add logo" },
    { id: "people", title: "Add licensed users", done: active > 0, route: "people", action: "Add users" },
    { id: "directory", title: "Connect a directory", done: directoryConnected(dirStatus), href: "/directory", action: "Connect directory" },
    { id: "template", title: "Choose a default signature", done: state.templates.some((t) => t.is_default), route: "signatures", action: "Open signatures" },
    { id: "legal", title: "Publish a legal notice", done: state.legal.some((n) => n.is_active), route: "legal", action: "Open legal notices" },
    { id: "deliver", title: "Enable a delivery channel", done: deliveryChannels(channels).live > 0, route: "rollout", action: "Open deploy" },
    { id: "signin", title: "Switch to IT sign-in", done: !!state.sso, route: "access", action: "View sign-in" },
  ];
}
