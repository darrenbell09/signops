# Docker Compose (Advanced)

This is the Advanced path for people who already run Docker. Most IT admins should start at [Getting started](getting-started.md) and pick Azure, AWS, Google Cloud, or a VPS.

You will install Docker, download SignOps, start it, and open it in your browser.

## Before you start

You need:

- A Windows, Mac, or Linux computer that can run Docker
- Permission to install software on that computer
- About 20 minutes

**Docker** is a tool that runs SignOps in a sealed package, so you do not install Python by hand.

## Steps

1. Install Docker Desktop from the Docker website, then start it. Wait until Docker says it is running.  
   Screenshot placeholder: Docker Desktop running.

2. Download SignOps. In a terminal, run:

   ```bash
   git clone https://github.com/darrenbell09/signops.git
   cd signops
   ```

   A **terminal** is the window where you type commands. On Windows, use PowerShell.  
   Screenshot placeholder: terminal in the `signops` folder.

3. Create the settings file. This writes a private `.env` file (no shared admin token).

   Windows PowerShell:

   ```powershell
   .\scripts\setup.ps1 --defaults
   ```

   Mac or Linux:

   ```bash
   ./scripts/setup.sh --defaults
   ```

   Screenshot placeholder: setup finished.

4. Make the data folder writable by SignOps. On Mac or Linux:

   ```bash
   mkdir -p data/assets && sudo chown -R 10001:10001 data
   ```

   On Windows with Docker Desktop, create the folder if needed:

   ```powershell
   mkdir data\assets
   ```

   If Docker later says it cannot write to `data`, ask whoever manages the computer to give that folder write access.

5. Start SignOps:

   ```bash
   docker compose up -d
   ```

   The first start downloads the SignOps image. Wait until the command finishes.  
   Screenshot placeholder: `docker compose up -d` finished.

6. Open [http://127.0.0.1:8742/setup](http://127.0.0.1:8742/setup) on this computer (loopback unlock), or read the one-time setup code from the container log:

   ```bash
   docker logs signops 2>&1 | grep -F 'SignOps setup code' | tail -1
   ```

   Screenshot placeholder: SignOps setup screen.

7. Finish setup: confirm the address, connect a directory or import CSV, and configure Microsoft or Google IT sign-in.

8. Sign in at `/login`. Set the organization name, upload a logo, and add people. You can import [`static/sample-employees.csv`](../static/sample-employees.csv) to try the console.

## Keep it private

This path listens only on your own computer (`127.0.0.1`). Other people on the network cannot open it. That is the safe default.

Do not put SignOps on the public internet until it has HTTPS and IT sign-in. Those production steps are in [Advanced setup](advanced.md).

## Upgrade later

In the `signops` folder:

```bash
docker compose pull && docker compose up -d
```

## Stop SignOps

```bash
docker compose down
```

Your data stays in the `data` folder.

## If something fails

See [Troubleshooting](troubleshooting.md).

## Next

- Connect Microsoft 365: [self-hosted-setup.md](self-hosted-setup.md)
- Connect Google Workspace: [google-setup.md](google-setup.md)
- Other install methods: [Advanced setup](advanced.md)
