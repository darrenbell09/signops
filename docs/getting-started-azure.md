# Azure Easy setup

**Coming in v0.5.** The Deploy to Azure button and template are not in the current release.

Until then, use [Run SignOps today with Docker](getting-started-today.md).

Azure is listed first for Microsoft 365 organizations.

## What you will need (when this ships)

- A Microsoft 365 admin account
- An Azure subscription (a billing account for Azure)
- A web browser

You will not edit a `.env` file on the Easy path.

## Easy setup: 4 steps (Coming in v0.5)

1. Click **Deploy to Azure** and sign in.  
   Screenshot placeholder: Deploy to Azure button.

2. Confirm the short form. Resource group and region are the main choices. Other values are already filled. Click create.  
   Screenshot placeholder: Azure Easy form.

3. When Azure finishes, open **Outputs**. Copy the setup code and the HTTPS address.  
   Screenshot placeholder: Azure Outputs.

4. Open the HTTPS address. The in-app wizard continues from there.  
   Screenshot placeholder: SignOps setup unlock screen.

The shared wizard is also **Coming in v0.5**. It will ask for the setup code, create the first admin, confirm the address, and connect Microsoft 365 or Google Workspace.

## What Easy setup will turn on

- SignOps on Azure Container Apps
- A PostgreSQL database (so data survives a restart)
- File storage for logos
- Generated secrets
- Backups
- An HTTPS address from Azure

A custom domain is Advanced setup, or a later step.

## Advanced setup (Coming in v0.5)

Advanced setup will let you choose database size, storage, region, custom domain, backup retention, and whether IT sign-in is required on first run.

## After setup

Connect Microsoft 365 with [self-hosted-setup.md](self-hosted-setup.md). Production use should switch from the first local admin to Microsoft IT sign-in.
