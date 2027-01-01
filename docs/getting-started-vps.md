# VPS Easy setup

**VPS** means a virtual private server: a Linux computer you rent. AWS Lightsail is one example. Any Linux VM you already have can use the same installer.

No provider currently offers a SignOps marketplace image. Easy setup on a VPS is: create the server, paste the installer, turn backups on, then open the address.

## What you need

- An account on the VPS provider
- A web browser

## Easy setup on Lightsail: 7 steps

1. Start creating a Linux instance. Use a base Linux image such as Ubuntu.  
   Screenshot placeholder: Lightsail create instance.

2. Choose the Easy size named in the docs.  
   Screenshot placeholder: Lightsail size choice.

3. Paste this launch script. Turn on automatic snapshots.  
   A **snapshot** is a backup of the whole server.  
   The launch script downloads the installer and runs it with bash.

```bash
#!/bin/bash
set -eu
apt-get update -y
apt-get install -y curl ca-certificates
curl -fsSLO https://raw.githubusercontent.com/darrenbell09/signops/v0.5.0/scripts/install-vm.sh
bash install-vm.sh --release v0.5.0 --source-url https://raw.githubusercontent.com/darrenbell09/signops/v0.5.0/scripts/install-vm.sh
```

   Screenshot placeholder: launch script and snapshots.

4. Create the instance and wait.  
   Screenshot placeholder: instance running.

5. Open the instance **Networking** tab. Add an **HTTPS** rule for TCP port 443 on the IPv4 firewall and the IPv6 firewall. A new Lightsail Linux instance opens SSH and HTTP only. SignOps first-run uses HTTPS.  
   Screenshot placeholder: Lightsail HTTPS firewall rule.

6. Open the instance with browser SSH. Copy the HTTPS address from `/var/log/cloud-init-output.log`. Read the one-time setup code from the SignOps container log: `docker logs signops 2>&1 | grep -F 'SignOps setup code' | tail -1`. Recovery: `docker exec signops python -m app.recover_signin --yes`. Open the HTTPS address.  
   Screenshot placeholder: setup code in docker logs and address.

7. Enter the setup code and finish the in-app wizard.  
   Screenshot placeholder: SignOps setup unlock screen.

## HTTPS on a VPS

The installer handles HTTPS on the server. The provider firewall must allow TCP port 443.

Until a DNS name points at the server, the first address may show a browser warning. Use that address only to finish setup. Production use with real mail needs a trusted certificate.

## If the server already exists

Run the one documented installer command, then finish the wizard.

```bash
curl -fsSLO https://raw.githubusercontent.com/darrenbell09/signops/v0.5.0/scripts/install-vm.sh
sudo bash install-vm.sh --release v0.5.0 --source-url https://raw.githubusercontent.com/darrenbell09/signops/v0.5.0/scripts/install-vm.sh --public-ip YOUR.PUBLIC.IP
```

## Advanced setup

Advanced setup lets you choose plan size, region, SSH keys, custom domain, an optional load balancer, and backup schedule.

## After setup

Turn backups on if the provider did not. The installer writes a daily database backup under `/var/backups/signops`. Copy those files off the server, for example with `scp`. A backup that stays only on this disk is lost with the disk. A lost server without an off-server copy loses SignOps data.

Connect Microsoft 365 or Google Workspace. Switch from the first local admin to IT sign-in before production use.
