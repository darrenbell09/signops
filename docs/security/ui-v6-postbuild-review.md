# UI v6 post-build security review

Tip: `signops-designer` post-build **368bd8e** (SignOps pin stack tip after delta review append).

## Result: Pass

- CSP unchanged for the embedded designer host.
- Embedded CSP violations / external requests: **0 / 0**.
- No High findings on T1–T14 re-check.

Not for merge; documentation only for the stacked UI v6 review.

---

## Delta review (Round 3–4 tip fixes)

Scope: final stack tips after Round 3 UI fixes (shell primary/Jump-to/checklist ticks; Overview layout; designer photo/badge/gallery/history; host `topEnd` More) and the Round 4 Overview checklist alignment fix. Re-check of T1–T14 focus areas below.

### Verdict: **Pass** (no High findings)

| ID | Sev | Area | Evidence | Recommendation |
|---|---|---|---|---|
| S1 | Info | Intl / timestamps | Designer `time.ts` `toLocaleString(undefined, { timeZoneName: "short" })`; console `common.js` `fmt` / `fmtAudit` use viewer locale after `parseTs` treats naive ISO as UTC | Keep; do not inject server TZ into client formatters. |
| S2 | Info | Tooltips | Overview disabled primary: `review.title = "Enable a delivery channel…"` (`dashboard.js`); other `title=` strings are static copy | Safe (`title` attribute / text). No HTML tooltips. |
| S3 | Info | Gallery / history | Designer Duplicate/Restore are local model ops; host persist/upload still go through `designer-host.js` `onSave` / `onUpload` → `api()` | Backend version history remains Low follow-up (T10/T12). |
| S4 | Low | Add logo | `sod-add-logo` → `href="#assets"`; host does not yet route the fragment to Assets | No open redirect. Optional: host click → `ctx.go("assets")`. |
| S5 | Info | Provider channels | `overview.js` `channelForProvider` / `app.js` filter + hide non-tenant cards | M365 vs Google only; no secrets in client. |
| S6 | Info | CSP | `app/security_headers.py` console CSP unchanged (`script-src 'self'`; `style-src 'self' 'unsafe-inline'`); measured 0/0 on review captures | Residual Low for `unsafe-inline` styles (pre-agreed). |
| S7 | Info | Host More | `designer-host.js` `topEnd` → `.sod-host-more` in designer top bar | UI chrome only. |
| S8 | Info | Overview checklist CSS | `.ov-block .checks` stretch + `width: 100%` so global `.checks` cannot center-shrink rows | Presentation only. |

### Architecture notes since prior Pass

- Designer Round 3: photo square CSS scoped so logo still hugs; dark-logo badge on logo body; gallery sticky footer + ×; history label split; Intl zone labels; optional gallery placeholders.
- SignOps Round 3: `--primary` mapped to `--so-primary-btn`; disabled primary at 50% opacity with `title`; Jump-to shows Ctrl/⌘K; checklist ticks; Overview empty/data layout; `100%` formatting; host More via `topEnd`.
- Round 4: Overview checklist rows full-width left-aligned under `.ov-block` (fixes global form `.checks` collision).
- Trust boundaries T1–T14 unchanged; pin rebuild CI still gates `DESIGNER_SHA`.

**High findings:** none. No code security fix required for this delta.
