# SignOps setup

Start here: [Getting started](getting-started.md). That page lets you choose where to run SignOps.

## Choose a host

- [Azure](getting-started-azure.md) — listed first for Microsoft 365
- [AWS](getting-started-aws.md)
- [Google Cloud](getting-started-google-cloud.md)
- [A VPS](getting-started-vps.md)

## After SignOps is running

1. Enter the one-time setup code from the server log (or loopback `/setup` on the host).
2. Confirm the public address.
3. Add licensed users from a CSV, or connect the directory from **Setup → Connect directory** (`/#connect`) — choose Microsoft 365, Google Workspace, or CSV, then Prepare / save / validate. Sync lives on `/#sync`.
4. Finish setup with Microsoft or Google IT sign-in, then sign in at `/login`.
5. Preview a signature.
6. Recovery later: `python -m app.recover_signin` on the server.

Directory connect needs a durable database and, for Microsoft 365, certificate files on a mounted volume. Serverless hosts with SQLite under `/tmp` cannot finish connect; see [troubleshooting](troubleshooting.md#directory-connect-goes-in-circles).

- Microsoft 365 directory: [self-hosted-setup.md](self-hosted-setup.md)
- Google Workspace: [google-setup.md](google-setup.md)
- Outlook add-in: [phase2d-outlook-addin.md](phase2d-outlook-addin.md)
- Permissions: [phase2-permissions.md](phase2-permissions.md)

## Advanced

Docker Compose, Python, manual `.env`, PostgreSQL, production HTTPS, and IT sign-in: [Advanced setup](advanced.md).

If something fails: [Troubleshooting](troubleshooting.md).
