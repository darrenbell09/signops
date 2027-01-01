# Google Cloud Easy setup

This path uses **Open in Cloud Shell** and a guided tutorial. It does not use a “Run on Google Cloud” button.

## What you need

- A Google account that can create a Google Cloud project
- Billing turned on for that project
- A web browser

## Easy setup: 6 steps

1. Click **Open in Cloud Shell** and sign in. The tutorial is pinned to the v0.5.0 release.

   [Open in Cloud Shell](https://ssh.cloud.google.com/cloudshell/editor?cloudshell_git_repo=https%3A%2F%2Fgithub.com%2Fdarrenbell09%2Fsignops&cloudshell_git_branch=v0.5.0&cloudshell_tutorial=docs%2Fcloudshell-tutorial.md)

   **Cloud Shell** is a terminal in the Google Cloud website.  
   Screenshot placeholder: Open in Cloud Shell.

2. Choose or create a project. Confirm billing if Google asks.  
   Screenshot placeholder: project picker.

3. Follow the Easy tutorial. Region is the main choice. Other values are already chosen.  
   Screenshot placeholder: Cloud Shell tutorial.

4. Wait for the deploy script to finish.  
   Screenshot placeholder: script finished.

5. Copy the `run.app` address from the script output. Open **Cloud Run → signops → Logs** and search for `SignOps setup code`. Recovery: `python -m app.recover_signin` in the running container.  
   Screenshot placeholder: Cloud Shell output and log line.

6. Open the HTTPS address. Enter the setup code and finish the in-app wizard.  
   Screenshot placeholder: SignOps setup unlock screen.

## What Easy setup turns on

- SignOps on Cloud Run, kept at one instance so the sign-in limit covers the site
- A Cloud SQL PostgreSQL database
- File storage for logos, reachable only from the SignOps subnet
- Secrets in Secret Manager
- Backups
- The default `run.app` HTTPS address
- Sign-in limits use the visitor address from Cloud Run

A production custom domain needs DNS and a load balancer. That is Advanced setup, or a later step.

## Advanced setup

Advanced setup lets you choose database size, Cloud Run size, region, custom domain, backup retention, and minimum instances.

## After setup

Connect Google Workspace with the wizard Cloud Shell command. Enter the Google Cloud project ID and the SignOps runtime identity, or let the command ask for them. The Advanced steps are in [google-setup.md](google-setup.md). Switch from the first local admin to Google IT sign-in before production use.
