# Advanced setup

This page is for people who already run servers, Docker, or Python. If you are new to SignOps, start at [Getting started](getting-started.md).

Docker Compose is an Advanced option: [Docker Compose](getting-started-today.md).

## Docker Compose details

Default image: `ghcr.io/darrenbell09/signops:latest`.

To pin a release, set `image: ghcr.io/darrenbell09/signops:0.4.0` (or another published tag) in `docker-compose.yml`.

To build from local source, uncomment `build: .` or run `docker compose build`.

Compose binds `127.0.0.1:8742` only. The container runs as UID/GID `10001`. Data lives in `./data`.

Optional PostgreSQL:

```bash
# In .env:
# DATABASE_URL=postgresql://signops:<password>@postgres:5432/signops
# POSTGRES_USER=signops
# POSTGRES_PASSWORD=<password>
# POSTGRES_DB=signops
docker compose --profile postgres up -d
```

Never leave `POSTGRES_PASSWORD` at the compose default `changeme`.

## Setup wizard (command line)

The command-line wizard writes `.env` for Docker and local Python. Cloud and VPS Easy setup use the in-app wizard after deploy.

```bash
python scripts/setup.py              # interactive
python scripts/setup.py --defaults   # local evaluation
./scripts/setup.sh --defaults        # Linux / macOS
```

```powershell
.\scripts\setup.ps1 --defaults
```

If `.env` already exists, the wizard asks before overwrite and writes a `.bak` file.

Print settings for a managed host without writing a local file:

```bash
python scripts/setup.py --defaults --mode production \
  --public-base-url https://signatures.example.com \
  --print-env --no-write
```

Production mode requires an `https://` address with a real hostname.

## Local Python

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/setup.py --defaults
uvicorn app.main:app --host 127.0.0.1 --port 8742
```

Hash-checked install: `pip install --require-hashes -r requirements.lock`.

## Console access (IT sign-in only)

There is no open console and no shared admin token. Management routes fail closed (HTTP 503) until Microsoft or Google IT sign-in is configured (`SSO_PROVIDERS`). First-run setup uses a one-time code in the server log (or loopback `/setup` where allowed). To reopen sign-in settings later, run `python -m app.recover_signin` on the server. Never set `ALLOWED_HOSTS=*`.

## Database

- SQLite is the default: `DATABASE_URL=sqlite:///./data/signops.db`
- PostgreSQL: set `DATABASE_URL` to a `postgres://` or `postgresql://` URL
- SignOps creates and migrates its schema on startup
- Back up SQLite before upgrades. On PostgreSQL, take your own backup

Do not put SQLite on a network share.

## Production

1. Put SignOps behind a TLS reverse proxy.
2. Keep the console reachable by IT only, unless the Outlook add-in needs its public HTTPS routes.
3. Set `PUBLIC_BASE_URL` to the exact address people use, scheme and host, no path.
4. Set `ALLOWED_HOSTS` to exact hostnames if a proxy forwards another name.
5. Configure IT sign-in (`SSO_PROVIDERS=entra`, `google`, or `entra,google`) during setup or in `.env`.
6. Store credential files outside the repo, readable only by the SignOps account (`chmod 600`).

Behind a proxy, run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy IP>`. Never `*`.

IT sign-in setup: [self-hosted-setup.md](self-hosted-setup.md) section 6.

## Settings list

Every setting is in [`.env.example`](../.env.example). SignOps reads settings at startup. Restart after a change.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Outlook add-in tests need Node 20 or newer. See the README.

## Related guides

- [Setup hub](setup.md)
- [Self-hosted directory and delivery](self-hosted-setup.md)
- [Google Workspace](google-setup.md)
- [Outlook add-in](phase2d-outlook-addin.md)
- [Troubleshooting](troubleshooting.md)
