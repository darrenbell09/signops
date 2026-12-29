# VPS Easy setup

**Coming in v0.5.** The Linux VM installer is not in the current release.

Until then, use [Run SignOps today with Docker](getting-started-today.md).

**VPS** means a virtual private server: a Linux computer you rent. AWS Lightsail is one example. Any Linux VM you already have can use the same installer later.

No provider currently offers a SignOps marketplace image. Easy setup on a VPS will be: create the server, paste the installer, turn backups on, then open the address.

## What you will need (when this ships)

- An account on the VPS provider
- A web browser

## Easy setup on Lightsail: 6 steps (Coming in v0.5)

1. Start creating a Linux instance.  
   Screenshot placeholder: Lightsail create instance.

2. Choose the Easy size named in the docs. The smallest plan will be tested before it is recommended.  
   Screenshot placeholder: Lightsail size choice.

3. Paste the installer launch script. Turn on automatic snapshots.  
   A **snapshot** is a backup of the whole server.  
   Screenshot placeholder: launch script and snapshots.

4. Create the instance and wait.  
   Screenshot placeholder: instance running.

5. Copy the setup code from the documented output location. Open the printed address.  
   Screenshot placeholder: setup code and address.

6. Continue in the shared wizard.  
   Screenshot placeholder: SignOps setup unlock screen.

## HTTPS on a VPS

Lightsail certificates attach to load balancers and similar services, not to a bare instance. The installer will handle HTTPS on the server.

Until a DNS name points at the server, the first address may show a browser warning. Use that address only to finish setup. Production use with real mail needs a trusted certificate.

## If the server already exists

Easy setup will be one documented installer command, then the wizard. That command is **Coming in v0.5**.

## Advanced setup (Coming in v0.5)

Advanced setup will let you choose plan size, region, SSH keys, custom domain, an optional load balancer, and backup schedule.

## After setup

Turn backups on if the provider did not. A lost server without backups loses SignOps data.

Connect Microsoft 365 or Google Workspace. Production use should switch from the first local admin to IT sign-in.
