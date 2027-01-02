// Steps for guided setup inside the console. The pre-login /setup wizard is separate.
import { allRules, coverage, deliveryChannels, directoryConnected } from "./overview.js";

const STEPS = [
  { id: "brand", title: "Organization", lede: "The name and colors used across your signatures." },
  { id: "logo", title: "Logo", lede: "Upload a PNG, JPEG, GIF or WebP image.", optional: true },
  { id: "people", title: "Licensed users", lede: "Import a CSV or connect your directory.", optional: true },
  { id: "signature", title: "Default signature", lede: "Everyone gets this signature unless a rule or override says otherwise." },
  { id: "legal", title: "Legal notice", lede: "The disclaimer added under each signature.", advanced: true, optional: true },
  { id: "rules", title: "Assignment rules", lede: "Give groups or OUs their own signature.", advanced: true, optional: true },
  { id: "internal", title: "Internal mail", lede: "Use a shorter signature, or none, for internal mail in Outlook.", advanced: true, optional: true },
  { id: "signin", title: "Admin sign-in", lede: "Let admins sign in with Microsoft Entra ID or Google.", advanced: true, optional: true },
  { id: "deliver", title: "Delivery", lede: "How signatures reach mailboxes.", optional: true },
  { id: "finish", title: "Finish", lede: "Review what is in place." },
];

export function stepsFor(mode) {
  return STEPS.filter((s) => mode === "advanced" || !s.advanced);
}

// Keep the same step when switching modes, or the next one that exists in the new mode.
export function stepAfterSwitch(id, mode) {
  const order = STEPS.map((s) => s.id);
  const allowed = stepsFor(mode).map((s) => s.id);
  return order.slice(Math.max(0, order.indexOf(id))).find((s) => allowed.includes(s)) || allowed[0];
}

// What is true right now for a step: { done, summary }.
export function stepFacts(id, { state, rules, dirStatus, channels }) {
  const { active } = coverage(state.employees, state.templates);
  const tpl = state.templates.find((t) => t.is_default);
  const legal = state.legal.find((n) => n.is_active);
  const logo = state.assets.find((a) => a.id === state.org.logo_asset_id);
  const ruleCount = allRules(rules).length;
  const { live, total } = deliveryChannels(channels);
  const internal = state.org.internal_signature_mode || "same";
  const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const facts = {
    brand: [!!state.org.name, state.org.name],
    logo: [!!state.org.logo_asset_id, state.org.logo_asset_id ? (logo?.filename || "Logo set") : "No logo yet"],
    people: [active > 0, `${count(active, "licensed user")}${directoryConnected(dirStatus) ? " · directory connected" : ""}`],
    signature: [!!tpl, tpl ? tpl.name : "No default signature"],
    legal: [!!legal, legal ? `${legal.title} · v${legal.version}` : "No active legal notice"],
    rules: [ruleCount > 0, count(ruleCount, "rule")],
    internal: [internal !== "same", internal === "same" ? "Same as external mail" : `Internal mode: ${internal}`],
    signin: [!!state.sso, state.sso ? "Admin sign-in is on" : "Admin sign-in is off"],
    deliver: [live > 0, `${live} of ${total} delivery channels on`],
  };
  const [done, summary] = facts[id] || [false, ""];
  return { done, summary };
}

// Empty string means Continue is allowed; otherwise the reason it is not.
export function blockedReason(step, facts) {
  if (facts.done || step.id === "finish") return "";
  if (step.id === "people") return "Import a CSV or connect a directory to continue, or skip for now.";
  if (step.id === "signature") return "Choose a default signature to continue.";
  return step.optional ? "Finish this step to continue, or skip for now." : "Finish this step to continue.";
}
