# Security Policy

## Security model (summary)

SignOps is a self-hosted IT console for email signatures. In short:

- **Admin surface:** management APIs and the console require IT sign-in (Microsoft Entra ID or
  Google Workspace OIDC). Fail closed when sign-in is not configured for a protected route.
  First-run setup uses a one-time code in the server log or loopback unlock; recovery is CLI-only
  (`python -m app.recover_signin`). Legacy `SIGNOPS_ADMIN_TOKEN` / `SIGNOPS_SETUP_TOKEN` env vars
  have no effect.
- **Outlook add-in:** only `/addin/outlook/*`, `/.well-known/microsoft-officeaddins-allowed.json`,
  `/assets/*`, and `/` need to be internet-reachable; keep `/api/*` (except the token-protected
  add-in signature route) and the admin console on IT networks or behind proxy auth + SSO.
- **Rendered HTML:** signature and legal HTML are allowlist-sanitized before Copy HTML, bulk
  export, Gmail push, and the add-in. Person/org links (including `photo_url`) must be `https://`
  or empty; hex brand colors are validated before they enter inline styles.
- **Directory and push:** Google/Microsoft adapters use least-privilege scopes; keyless Google
  is preferred. Cross-process leases serialize sync and push across workers.
- **Transport:** when `PUBLIC_BASE_URL` is `https://` (or the request is HTTPS), responses include
  HSTS. Local `http://` installs do not.

See `docs/self-hosted-setup.md`, `docs/phase2d-outlook-addin.md`, and this file's reporting
section for operational detail.

## Reporting Security Vulnerabilities

If you discover a security vulnerability in SignOps, please report it via GitHub's private vulnerability reporting:

1. Go to the [Security Advisories](https://github.com/darrenbell09/signops/security/advisories) page
2. Click "Report a vulnerability"
3. Fill in the details of the vulnerability
4. Submit the report

GitHub's private vulnerability reporting ensures that the vulnerability details remain confidential until a fix is available.

## What to Include in Your Report

When reporting a security vulnerability, please include:

- A description of the vulnerability
- Steps to reproduce the issue
- Potential impact of the vulnerability
- Any suggested fixes or mitigations (optional)

## Response Timeline

We take security vulnerabilities seriously and will respond as quickly as possible. You can expect:

- An initial acknowledgment within 48 hours
- Regular updates on our progress
- Credit for responsible disclosure (if desired)

## Support Channels

For questions about SignOps security or this policy:

- **GitHub Issues**: For general security questions

**Do not use this channel to report vulnerabilities.** Use GitHub's private vulnerability reporting instead.

## Out of Scope

- Vulnerabilities in third-party dependencies (report these to the respective maintainers)
- Issues that require physical access to a user's machine
- Social engineering attacks

## Security Updates

Security updates will be released as patches to affected versions. We recommend:

- Subscribe to GitHub notifications for this repository
- Keep your SignOps installation up to date (Docker: `docker compose pull && docker compose up -d`, or pin a release tag such as `ghcr.io/darrenbell09/signops:0.4.0`)
- Review [GitHub Releases](https://github.com/darrenbell09/signops/releases) and the changelog table in [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md) for security-related updates
