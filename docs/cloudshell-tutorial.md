# Deploy SignOps on Google Cloud

This tutorial deploys SignOps with Easy defaults: Cloud Run, Cloud SQL PostgreSQL, persistent files, generated secrets, and backups.

## Choose a project

Pick or create a project and confirm billing if Google asks.

## Run Easy setup

```bash
bash deploy/gcp/deploy.sh --project "$(gcloud config get-value project)" --mode easy
```

Wait for the script to finish. Copy the HTTPS address and the setup code.

## Finish in the browser

Open the HTTPS address. Enter the setup code. Create the first admin. Confirm the address. Connect Google Workspace or skip and use a CSV. Finish setup.

A custom domain is Advanced setup, or a later step.
