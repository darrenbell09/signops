# Google Cloud Easy setup

**Coming in v0.5.** The Cloud Shell tutorial is not in the current release.

Until then, use [Run SignOps today with Docker](getting-started-today.md).

This plan does **not** publish a “Run on Google Cloud” button. Official support for that button was not confirmed.

## What you will need (when this ships)

- A Google account that can create a Google Cloud project
- Billing turned on for that project
- A web browser

## Easy setup: 6 steps (Coming in v0.5)

1. Click **Open in Cloud Shell** and sign in.  
   **Cloud Shell** is a terminal in the Google Cloud website.  
   Screenshot placeholder: Open in Cloud Shell.

2. Choose or create a project. Confirm billing if Google asks.  
   Screenshot placeholder: project picker.

3. Follow the Easy tutorial. Region is the main choice. Other values are already chosen.  
   Screenshot placeholder: Cloud Shell tutorial.

4. Wait for the deploy script to finish.  
   Screenshot placeholder: script finished.

5. Copy the `run.app` address and the setup code.  
   Screenshot placeholder: Cloud Shell output.

6. Open the HTTPS address. The in-app wizard continues from there.  
   Screenshot placeholder: SignOps setup unlock screen.

## What Easy setup will turn on

- SignOps on Cloud Run
- A Cloud SQL PostgreSQL database
- File storage for logos
- Secrets in Secret Manager
- Backups
- The default `run.app` HTTPS address

A production custom domain needs DNS and a load balancer. That is Advanced setup, or a later step.

## Advanced setup (Coming in v0.5)

Advanced setup will let you choose database size, Cloud Run size, region, custom domain, backup retention, and minimum instances.

## After setup

Connect Google Workspace with [google-setup.md](google-setup.md). Production use should switch from the first local admin to Google IT sign-in.
