# Getting started

This page is for an IT admin who wants SignOps running. You do not need to be a Linux expert.

**SignOps** is the IT console for company email signatures. Employees do not design signatures. You do.

## What works today

The cloud buttons, installer, and in-app first-run wizard are **Coming in v0.5**. They are not in the current release.

Today you can still run SignOps with Docker Compose. That path is a bit more technical. Follow [Run SignOps today with Docker](getting-started-today.md).

## Choose where to run SignOps

Pick the place that matches the cloud your organization already uses.

| Choice | Who it is for | Status |
|---|---|---|
| [Azure](getting-started-azure.md) | Microsoft 365 shops. Start here if you already use Microsoft. | Coming in v0.5 |
| [AWS](getting-started-aws.md) | Organizations already on AWS | Coming in v0.5 |
| [Google Cloud](getting-started-google-cloud.md) | Google Workspace shops, or anyone already on Google Cloud | Coming in v0.5 |
| [A VPS](getting-started-vps.md) | A low-cost Linux server, for example AWS Lightsail, or a server you already have | Coming in v0.5 |
| [Docker on a computer you control](getting-started-today.md) | Today’s working path | Available now |

**VPS** means a virtual private server: a Linux computer you rent in the cloud.

Each future host will offer:

- **Easy setup.** Safe defaults. Few questions. Short steps.
- **Advanced setup.** You choose size, region, domain, sign-in, and backup retention.

Easy setup will be the default.

## After SignOps is running

1. Open the SignOps address in your browser.
2. Sign in.
3. Add your company name and logo.
4. Connect Microsoft 365 or Google Workspace, or import a CSV of licensed users.
5. Preview a signature.

Directory connect details: [self-hosted-setup.md](self-hosted-setup.md) for Microsoft 365, [google-setup.md](google-setup.md) for Google Workspace.

## Words you will see

- **Admin token.** A long password for the SignOps console. Save it in a password manager.
- **HTTPS.** The padlock in the browser. Production SignOps needs it.
- **Licensed users.** People in your organization who get a signature.
- **Backup.** A saved copy so you can restore SignOps if the server fails.

## If something fails

Open [Troubleshooting](troubleshooting.md). Each item says what you see, what it means, and what to do.

Advanced install options (Python, `.env`, PostgreSQL, reverse proxy) are in [Advanced setup](advanced.md).
