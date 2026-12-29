# AWS Easy setup

**Coming in v0.5.** The Launch Stack link and CloudFormation template are not in the current release.

Until then, use [Run SignOps today with Docker](getting-started-today.md).

## What you will need (when this ships)

- An AWS account
- A web browser

You will not edit a `.env` file on the Easy path.

## Easy setup: 5 steps (Coming in v0.5)

1. Open the **Launch Stack** link and sign in.  
   Screenshot placeholder: AWS Launch Stack link.

2. Confirm the stack name and region. Easy defaults fill the rest.  
   Screenshot placeholder: CloudFormation Easy form.

3. If AWS asks you to acknowledge IAM resources, tick the box. Then create the stack.  
   **IAM** is AWS permission control. The template needs it to create the SignOps pieces.  
   Screenshot placeholder: IAM acknowledgement.

4. When the stack finishes, open **Outputs**. Copy the HTTPS address and the setup code.  
   Screenshot placeholder: CloudFormation Outputs.

5. Open the HTTPS address. The in-app wizard continues from there.  
   Screenshot placeholder: SignOps setup unlock screen.

## What Easy setup will turn on

- SignOps on Amazon ECS
- A PostgreSQL database
- File storage for logos
- Secrets in AWS Secrets Manager
- Backups
- A load balancer address

App Runner is not the SignOps path.

The first address may be the load balancer name. A custom domain is Advanced setup, or a later step. Production use with real mail needs a trusted HTTPS certificate.

## Advanced setup (Coming in v0.5)

Advanced setup will let you choose database size, compute size, region, custom domain, backup retention, and Multi-AZ if offered.

## After setup

Connect Microsoft 365 or Google Workspace. Production use should switch from the first local admin to IT sign-in.
