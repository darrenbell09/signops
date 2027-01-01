# Getting started

This page is for an IT admin who wants SignOps running. You do not need to be a Linux expert.

**SignOps** is the IT console for company email signatures. Employees do not design signatures. You do.

## Choose where to run SignOps

Pick the place that matches the cloud your organization already uses.

| Choice | Who it is for | Easy setup |
|---|---|---|
| [Azure](getting-started-azure.md) | Microsoft 365 shops. Start here if you already use Microsoft. | 4 steps |
| [AWS](getting-started-aws.md) | Organizations already on AWS | 5 steps |
| [Google Cloud](getting-started-google-cloud.md) | Google Workspace shops, or anyone already on Google Cloud | 6 steps |
| [A VPS](getting-started-vps.md) | A low-cost Linux server, for example AWS Lightsail, or a server you already have | 7 steps |

**VPS** means a virtual private server: a Linux computer you rent in the cloud.

Each host offers:

- **Easy setup.** Safe defaults. Few questions. Short steps.
- **Advanced setup.** You choose size, region, domain, sign-in, and backup retention.

Easy setup is the default.

Docker Compose, Python, and manual `.env` files are [Advanced setup](advanced.md).

## After SignOps is running

1. Open the SignOps address in your browser.
2. Enter the one-time setup code from the server logs (cloud deploy logs, `docker logs signops`, or the VM installer instructions). On the same host you can also open `/setup` from loopback when your deploy allows it.
3. Confirm the public address.
4. Connect Microsoft 365 or Google Workspace, or import a CSV of licensed users.
5. Finish setup. Sign in with Microsoft or Google (IT sign-in). Recovery later: `python -m app.recover_signin` on the server (Docker: `docker compose exec signops python -m app.recover_signin`).

Directory connect details: [self-hosted-setup.md](self-hosted-setup.md) for Microsoft 365, [google-setup.md](google-setup.md) for Google Workspace.

## Words you will see

- **Setup code.** A one-time code printed once in the SignOps server log. Knowing the web address is not enough.
- **IT sign-in.** Microsoft or Google accounts for the console. No shared admin password.
- **HTTPS.** The padlock in the browser. Production SignOps needs it.
- **Licensed users.** People in your organization who get a signature.
- **Backup.** A saved copy so you can restore SignOps if the server fails.

## If something fails

Open [Troubleshooting](troubleshooting.md). Each item says what you see, what it means, and what to do.
