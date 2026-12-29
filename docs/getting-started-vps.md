# VPS Easy setup

**VPS** means a virtual private server: a Linux computer you rent. AWS Lightsail is one example. Any Linux VM you already have can use the same installer.

No provider currently offers a SignOps marketplace image. Easy setup on a VPS is: create the server, paste the installer, turn backups on, then open the address.

## What you need

- An account on the VPS provider
- A web browser

## Easy setup on Lightsail: 6 steps

1. Start creating a Linux instance.  
   Screenshot placeholder: Lightsail create instance.

2. Choose the Easy size named in the docs.  
   Screenshot placeholder: Lightsail size choice.

3. Paste the installer launch script. Turn on automatic snapshots.  
   A **snapshot** is a backup of the whole server.  
   Screenshot placeholder: launch script and snapshots.

4. Create the instance and wait.  
   Screenshot placeholder: instance running.

5. Copy the setup code from the documented output location. Open the printed address.  
   Screenshot placeholder: setup code and address.

6. Enter the setup code and finish the in-app wizard.  
   Screenshot placeholder: SignOps setup unlock screen.

## HTTPS on a VPS

The installer handles HTTPS on the server.

Until a DNS name points at the server, the first address may show a browser warning. Use that address only to finish setup. Production use with real mail needs a trusted certificate.

## If the server already exists

Run the one documented installer command, then finish the wizard.

```bash
curl -fsSLO https://raw.githubusercontent.com/darrenbell09/signops/v0.5.0/scripts/install-vm.sh
sudo bash install-vm.sh
```

## Advanced setup

Advanced setup lets you choose plan size, region, SSH keys, custom domain, an optional load balancer, and backup schedule.

## After setup

Turn backups on if the provider did not. A lost server without backups loses SignOps data.

Connect Microsoft 365 or Google Workspace. Switch from the first local admin to IT sign-in before production use.
