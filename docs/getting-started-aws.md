# AWS Easy setup

## What you need

- An AWS account
- A web browser

You do not edit a `.env` file on the Easy path.

## Easy setup: 5 steps

1. Download the v0.5.0 template `deploy/aws/signops-aws.yaml`. In CloudFormation, choose **Create stack**, then **Upload a template file**, and select that file. A **Launch Stack** link works only when this same template is hosted on S3.  
   Screenshot placeholder: CloudFormation template upload.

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

The first address is the CloudFront HTTPS name. The load balancer accepts traffic only from CloudFront. Sign-in limits use the visitor address, not the CloudFront address. A custom domain is Advanced setup, or a later step. Production use with real mail needs a trusted HTTPS certificate. If the account is on the AWS Free plan and cannot keep 7 days of database backups, the stack keeps 1 day and still finishes.

## Advanced setup

Advanced setup lets you choose database size, compute size, region, custom domain, backup retention, and Multi-AZ if offered. A custom domain needs both the ACM certificate and the DNS name. Point that DNS name at the load balancer, then open the custom-domain HTTPS address from Outputs.

## After setup

Connect Microsoft 365 or Google Workspace. Switch from the first local admin to IT sign-in before production use.
