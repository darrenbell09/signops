#!/usr/bin/env bash
# SignOps Linux VM installer for Easy and Advanced VPS setup.
# Generates secrets on the server, keeps data on local disk, turns backups on,
# and prefers HTTPS. The admin never edits a .env file.

# Lightsail and other launch scripts may start this file with /bin/sh.
if [ -z "${BASH_VERSION:-}" ]; then
  case "$0" in
    install-vm.sh|*/install-vm.sh) exec bash "$0" "$@" ;;
    *) echo "Run this installer with bash." >&2; exit 1 ;;
  esac
fi

set -euo pipefail

RELEASE="v0.5.0"
IMAGE_TAG="0.5.0"
CADDY_IMAGE="caddy:2.10.2"
DOMAIN=""
PUBLIC_IP=""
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
  --public-ip ADDRESS    Public address to print when no domain is set.
  --backup-dir PATH      Advanced: backup directory. Backups stay on.
  --backup-keep-days N   Advanced: keep at least 7 days of backups.
  --source-url URL       The HTTPS URL this script was downloaded from. HTTP and unpinned refs are refused.
  --dry-run              Print the plan and exit.
USAGE
}

die() { echo "$*" >&2; exit 1; }

detect_public_ip() {
  local token ip
  # Lightsail Ubuntu 24 and Amazon Linux 2023 require an IMDSv2 token.
  token="$(curl -fsSL --max-time 2 -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 60" 2>/dev/null || true)"
  if [[ -n "$token" ]]; then
    ip="$(curl -fsSL --max-time 2 -H "X-aws-ec2-metadata-token: ${token}" http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null || true)"
    if [[ -n "$ip" ]]; then
      echo "$ip"
      return
    fi
  fi
  ip="$(curl -fsSL --max-time 2 http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null || true)"
  if [[ -n "$ip" ]]; then
    echo "$ip"
    return
  fi
  ip="$(curl -fsSL --max-time 2 -H "Metadata-Flavor: Google" http://169.254.169.254/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip 2>/dev/null || true)"
  if [[ -n "$ip" ]]; then
    echo "$ip"
    return
  fi
  curl -fsSL --max-time 2 http://169.254.169.254/metadata/v1/interfaces/public/0/ipv4/address 2>/dev/null || true
}

is_release_tag() {
  [[ "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --release) RELEASE="$2"; IMAGE_TAG="${2#v}"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --public-ip) PUBLIC_IP="$2"; shift 2 ;;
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
  echo "Would pull ghcr.io/darrenbell09/signops:${IMAGE_TAG}."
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
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq
    apt-get install -y -qq docker.io
    systemctl enable --now docker
  else
    die "Install Docker from your distribution packages, then run the installer again."
  fi
fi
command -v openssl >/dev/null || die "openssl is required to generate secrets on the server."
if ! command -v sqlite3 >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq
    apt-get install -y -qq sqlite3
  else
    die "Install sqlite3, then run the installer again. Backups use sqlite3 .backup."
  fi
fi

id signops >/dev/null 2>&1 || useradd --system --home /var/lib/signops --shell /usr/sbin/nologin signops
umask 077
mkdir -p "$DATA_DIR/assets" /etc/signops /etc/caddy "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
chown -R 10001:10001 "$DATA_DIR"
chmod 750 "$DATA_DIR"

PUBLIC_HOST="${DOMAIN}"
if [[ -z "$PUBLIC_HOST" ]]; then
  PUBLIC_HOST="${PUBLIC_IP}"
fi
if [[ -z "$PUBLIC_HOST" ]]; then
  PUBLIC_HOST="$(detect_public_ip)"
fi
[[ -n "$PUBLIC_HOST" ]] || die "Pass --public-ip or --domain. The installer could not detect a public address."
PUBLIC_BASE_URL="https://${PUBLIC_HOST}"

PROXY_IP="$(docker network inspect bridge --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}')"
[[ -n "$PROXY_IP" ]] || die "Could not detect the local HTTPS proxy address."

umask 077
cat > "$ENV_FILE" <<EOF
DATABASE_URL=sqlite:////app/data/signops.db
PUBLIC_BASE_URL=${PUBLIC_BASE_URL}
ALLOWED_HOSTS=${PUBLIC_HOST}
SIGNOPS_TRUSTED_PROXIES=${PROXY_IP}
EOF
chmod 600 "$ENV_FILE"

docker pull "ghcr.io/darrenbell09/signops:${IMAGE_TAG}"
docker pull "$CADDY_IMAGE"
docker rm -f signops >/dev/null 2>&1 || true
docker run -d --name signops --restart unless-stopped \
  --security-opt no-new-privileges:true \
  --env-file "$ENV_FILE" \
  -p 127.0.0.1:8742:8742 \
  -v "${DATA_DIR}:/app/data" \
  "ghcr.io/darrenbell09/signops:${IMAGE_TAG}"

if [[ -n "$DOMAIN" ]]; then
  cat > /etc/caddy/Caddyfile <<EOF
{
  admin off
}
${DOMAIN} {
  reverse_proxy 127.0.0.1:8742
}
EOF
else
  openssl req -x509 -newkey rsa:2048 -sha256 -days 30 -nodes \
    -keyout /etc/caddy/signops-first-run.key \
    -out /etc/caddy/signops-first-run.crt \
    -subj "/CN=${PUBLIC_HOST}" >/dev/null 2>&1
  chmod 600 /etc/caddy/signops-first-run.key
  cat > /etc/caddy/Caddyfile <<EOF
{
  admin off
}
:443 {
  tls /etc/caddy/signops-first-run.crt /etc/caddy/signops-first-run.key
  reverse_proxy 127.0.0.1:8742
}
EOF
fi
docker rm -f signops-https >/dev/null 2>&1 || true
docker run -d --name signops-https --restart unless-stopped --network host \
  --security-opt no-new-privileges:true \
  -v /etc/caddy:/etc/caddy \
  "$CADDY_IMAGE"

cat > /etc/cron.daily/signops-backup <<EOF
#!/bin/sh
set -eu
umask 077
stamp=\$(date +%Y%m%d)
mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"
stage=\$(mktemp -d)
trap 'rm -rf "\${stage}"' EXIT
sqlite3 /var/lib/signops/data/signops.db ".timeout 10000" ".backup '\${stage}/signops.db'"
if [ -d /var/lib/signops/data/assets ]; then
  cp -a /var/lib/signops/data/assets "\${stage}/assets"
fi
if [ -d /var/lib/signops/data/signops-secrets ]; then
  cp -a /var/lib/signops/data/signops-secrets "\${stage}/signops-secrets"
fi
tar -C "\${stage}" -czf "${BACKUP_DIR}/signops-\${stamp}.tar.gz" .
chmod 600 "${BACKUP_DIR}/signops-\${stamp}.tar.gz"
rm -rf "\${stage}"
find "${BACKUP_DIR}" -name 'signops-*.tar.gz' -mtime +${BACKUP_KEEP_DAYS} -delete
EOF
chmod 700 /etc/cron.daily/signops-backup

echo "HTTPS address: ${PUBLIC_BASE_URL}"
echo "Open /setup and enter the one-time setup code from the SignOps container log:"
echo "  docker logs signops 2>&1 | grep -F 'SignOps setup code' | tail -1"
echo "Because SIGNOPS_TRUSTED_PROXIES is set, loopback unlock without a code is disabled."
echo "Recovery later: docker exec signops python -m app.recover_signin --yes"
echo "Turn on provider snapshots or backups for this VM if they are not already on."
echo "Copy ${BACKUP_DIR} off this server. A backup that stays only on this disk is lost with the disk."
