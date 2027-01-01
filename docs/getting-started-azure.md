# Azure Easy setup

Azure is listed first for Microsoft 365 organizations.

## What you need

- A Microsoft 365 admin account
- An Azure subscription (a billing account for Azure)
- A web browser

You do not edit a `.env` file on the Easy path.

## Easy setup: 4 steps

1. Click **Deploy to Azure** and sign in. The button uses this repository’s compiled template, pinned to the v0.5.0 release.

   [![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2Fdarrenbell09%2Fsignops%2Fv0.5.0%2Fdeploy%2Fazure%2Fmain.json)

   Screenshot placeholder: Deploy to Azure button.

2. Confirm the short form. Resource group and region are the main choices. Other values are already filled. Click create.  
   Screenshot placeholder: Azure Easy form.

3. When Azure finishes, open **Outputs**. Copy the **httpsUrl**. Read **setupCodeInstructions** in Outputs, then open **Container App → Log stream** and search for `SignOps setup code` after the replica starts. Recovery: `python -m app.recover_signin` in the container console.  
   Screenshot placeholder: Azure Outputs and log line.

4. Open the HTTPS address. Enter the setup code. Confirm the address. Connect Microsoft 365 or skip and use a CSV. Finish setup with IT sign-in.  
   Screenshot placeholder: SignOps setup unlock screen.

## What Easy setup turns on

- SignOps on Azure Container Apps
- A PostgreSQL database, so data survives a restart. The database accepts connections only from the SignOps app.
- File storage for logos
- Generated secrets
- Backups
- An HTTPS address from Azure
- Sign-in limits use the visitor address from the Container Apps proxy

A custom domain is Advanced setup, or a later step.

## Advanced setup

Advanced setup lets you choose database size, storage, region, custom domain, backup retention, and whether IT sign-in is required on first run.

## After setup

Connect Microsoft 365 with the wizard script. Install the module once with `Install-Module Microsoft.Graph -Scope CurrentUser`, then run the script on Windows or macOS with a browser sign-in. Do not run it in Azure Cloud Shell or on Linux. The Advanced certificate steps are in [self-hosted-setup.md](self-hosted-setup.md). Switch from the first local admin to Microsoft IT sign-in before production use.
