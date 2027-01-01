# Design note: console polish nice-to-haves (#74)

Follow-ups from the Studio design check on PR #73. Presentation-only. Single-tenant installs keep one IdP (v0.6.0).

## Choices

| Item | Approach |
|---|---|
| Active nav icon near-white | Basecoat remaps `--accent` to a surface. Point `.tab.active .nav-icon` at `--so-accent` (same as checkbox / Connect steppers). Do **not** globally remap `--accent` — Basecoat surfaces still need the surface token. |
| `Install-Module …` | Mono `code` + Copy via the existing Connect `readonlyMono` helper. |
| `bootstrap` Activity | Map to **Workspace created** in `auditLabel` LABELS (Overview + Audit). |
| Signatures preview crop | Keep the scaled iframe crop; add a bottom-edge fade on `.sig-preview` so the cut is soft. |
| Server rule status card | Reuse Directory sync `provider-facts` dl key/value for M365 and Google status cards. |
| Technical details | Match Connect Advanced: summary + chevron (`connect-advanced-summary` / chevron classes). |
| Recent runs vs current IdP | Keep history. When a chosen IdP is known, label other-provider runs as a previous provider instead of hiding them. |
| Sync Connect CTA | Replace dual-IdP “Connect Microsoft 365 or Google Workspace…” with **Change directory on Connect**. |

## Out of scope

Auth, sessions, APIs, permissions, and env vars are unchanged.
