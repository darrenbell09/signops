# AWS Easy setup

## What you need

- An AWS account
- A web browser

You do not edit a `.env` file on the Easy path.

## Easy setup: 5 steps

1. Open the **Launch Stack** link and sign in. AWS requires that link to use the v0.5.0 template hosted on S3.  
   Screenshot placeholder: AWS Launch Stack link.

2. Confirm the stack name and region. Easy defaults fill the rest.  
   Screenshot placeholder: CloudFormation Easy form.

3. If AWS asks you to acknowledge IAM resources, tick the box. Then create the stack.  
   **IAM** is AWS permission control. The template needs it to create the SignOps pieces.  
   Screenshot placeholder: IAM acknowledgement.

4. When the stack finishes, open **Outputs**. Copy the HTTPS address and the setup code.  
   Screenshot placeholder: CloudFormation Outputs.

5. Open the HTTPS address. Enter the setup code and finish the in-app wizard.  
   Screenshot placeholder: SignOps setup unlock screen.

## What Easy setup turns on

- SignOps on Amazon ECS
- A PostgreSQL database
- File storage for logos
- Secrets in AWS Secrets Manager
- Backups
- A load balancer address

The first address may be the load balancer name. A custom domain is Advanced setup, or a later step. Production use with real mail needs a trusted HTTPS certificate.

## Advanced setup

Advanced setup lets you choose database size, compute size, region, custom domain, backup retention, and Multi-AZ if offered.

## After setup

Connect Microsoft 365 or Google Workspace. Switch from the first local admin to IT sign-in before production use.
