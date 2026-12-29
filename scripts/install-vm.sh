#!/usr/bin/env bash
# SignOps Linux VM installer for Easy and Advanced VPS setup.
# Generates secrets on the server, keeps data on local disk, turns backups on,
# and prefers HTTPS. The admin never edits a .env file.

set -euo pipefail

RELEASE="v0.5.0"
IMAGE_TAG="v0.5.0"
DOMAIN=""
BACKUP_DIR="/var/backups/signops"
BACKUP_KEEP_DAYS="7"
DATA_DIR="/var/lib/signops/data"
ENV_FILE="/etc/signops/signops.env"
TOKEN_FILE="/root/signops-setup-code"
DRY_RUN=0
SOURCE_URL=""

usage() {
  cat <<'USAGE'
Usage: sudo bash install-vm.sh [options]

  --release TAG          Release tag to install (default: v0.5.0). Branches are refused.
  --domain HOST          Advanced: DNS name for a trusted HTTPS certificate.
  --backup-dir PATH      Advanced: backup directory. Backups stay on.
  --backup-keep-days N   Advanced: keep at least 7 days of backups.
  --source-url URL       The HTTPS URL this script was downloaded from. HTTP and unpinned refs are refused.
  --dry-run              Print the plan and exit.
USAGE
}

die() { echo "$*" >&2; exit 1; }

is_release_tag() {
  [[ "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --release) RELEASE="$2"; IMAGE_TAG="$2"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --backup-keep-days) BACKUP_KEEP_DAYS="$2"; shift 2 ;;
    --source-url) SOURCE_URL="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

is_release_tag "$RELEASE" || die "Pin the installer to a release tag such as v0.5.0. Branch names are refused."
[[ "$BACKUP_KEEP_DAYS" -ge 7 ]] || die "Backup retention must be at least 7 days. Backups cannot be turned off."

if [[ -n "$SOURCE_URL" ]]; then
  [[ "$SOURCE_URL" == https://* ]] || die "Download the installer over HTTPS only."
  [[ "$SOURCE_URL" != *"/main/"* && "$SOURCE_URL" != *"/master/"* ]] || die "Unpinned branch URLs are refused."
  [[ "$SOURCE_URL" == *"/${RELEASE}/"* ]] || die "The installer URL must include the release tag ${RELEASE}."
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "Would install SignOps ${RELEASE} with local data in ${DATA_DIR}."
  echo "Would keep backups in ${BACKUP_DIR} for ${BACKUP_KEEP_DAYS} days."
  if [[ -n "$DOMAIN" ]]; then
    echo "Would request a trusted HTTPS certificate for ${DOMAIN}."
  else
    echo "Would enable HTTPS with a first-run certificate. Production mail use needs a trusted certificate."
  fi
  exit 0
fi

[[ "$(id -u)" -eq 0 ]] || die "Run the installer with sudo."

if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
command -v openssl >/dev/null || die "openssl is required to generate secrets on the server."

id signops >/dev/null 2>&1 || useradd --system --home /var/lib/signops --shell /usr/sbin/nologin signops
mkdir -p "$DATA_DIR/assets" /etc/signops "$BACKUP_DIR"
chown -R 10001:10001 "$DATA_DIR"
chmod 750 "$DATA_DIR"

if [[ ! -f "$TOKEN_FILE" ]]; then
  openssl rand -hex 24 > "$TOKEN_FILE"
fi
chmod 600 "$TOKEN_FILE"
SETUP_TOKEN="$(tr -d '\n' < "$TOKEN_FILE")"

PUBLIC_HOST="${DOMAIN}"
if [[ -z "$PUBLIC_HOST" ]]; then
  PUBLIC_HOST="$(hostname -I 2>/dev/null | awk '{print $1}')"
  PUBLIC_HOST="${PUBLIC_HOST:-127.0.0.1}"
fi
PUBLIC_BASE_URL="https://${PUBLIC_HOST}"

umask 077
cat > "$ENV_FILE" <<EOF
DATABASE_URL=sqlite:////app/data/signops.db
PUBLIC_BASE_URL=${PUBLIC_BASE_URL}
ALLOWED_HOSTS=${PUBLIC_HOST}
SIGNOPS_SETUP_TOKEN=${SETUP_TOKEN}
EOF
chmod 600 "$ENV_FILE"

docker pull "ghcr.io/darrenbell09/signops:${IMAGE_TAG}"
docker rm -f signops >/dev/null 2>&1 || true
docker run -d --name signops --restart unless-stopped \
  --env-file "$ENV_FILE" \
  -p 127.0.0.1:8742:8742 \
  -v "${DATA_DIR}:/app/data" \
  "ghcr.io/darrenbell09/signops:${IMAGE_TAG}"

if [[ -n "$DOMAIN" ]]; then
  cat > /etc/caddy/Caddyfile <<EOF
${DOMAIN} {
  reverse_proxy 127.0.0.1:8742
}
EOF
else
  mkdir -p /etc/caddy
  openssl req -x509 -newkey rsa:2048 -sha256 -days 30 -nodes \
    -keyout /etc/caddy/signops-first-run.key \
    -out /etc/caddy/signops-first-run.crt \
    -subj "/CN=${PUBLIC_HOST}" >/dev/null 2>&1
  chmod 600 /etc/caddy/signops-first-run.key
  cat > /etc/caddy/Caddyfile <<EOF
:443 {
  tls /etc/caddy/signops-first-run.crt /etc/caddy/signops-first-run.key
  reverse_proxy 127.0.0.1:8742
}
EOF
fi
docker rm -f signops-https >/dev/null 2>&1 || true
docker run -d --name signops-https --restart unless-stopped --network host \
  -v /etc/caddy:/etc/caddy \
  caddy:2

cat > /etc/cron.daily/signops-backup <<EOF
#!/bin/sh
set -eu
stamp=\$(date +%Y%m%d)
mkdir -p "${BACKUP_DIR}"
tar -C /var/lib/signops -czf "${BACKUP_DIR}/signops-\${stamp}.tar.gz" data
find "${BACKUP_DIR}" -name 'signops-*.tar.gz' -mtime +${BACKUP_KEEP_DAYS} -delete
EOF
chmod 700 /etc/cron.daily/signops-backup

echo "HTTPS address: ${PUBLIC_BASE_URL}"
echo "Setup code: ${SETUP_TOKEN}"
echo "Save the setup code in a password manager. It is also stored in ${TOKEN_FILE}."
echo "Turn on provider snapshots or backups for this VM if they are not already on."
