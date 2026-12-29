#!/usr/bin/env bash
# SignOps Easy/Advanced deploy for Google Cloud Shell.
# Creates Cloud Run, Cloud SQL PostgreSQL, Filestore, Secret Manager secrets, and backups.
# Does not put SQLite on Filestore or Cloud Run disk.

set -euo pipefail

MODE="easy"
REGION="us-central1"
PROJECT=""
SQL_TIER="db-f1-micro"
SQL_DISK_GB="10"
RUN_CPU="1"
RUN_MEMORY="512Mi"
BACKUP_RETENTION="7"
MIN_INSTANCES="1"
CUSTOM_DOMAIN=""
IMAGE_TAG="0.5.0"

usage() {
  cat <<'USAGE'
Usage: deploy.sh --project PROJECT_ID [options]

  --mode easy|advanced
  --region REGION
  --sql-tier TIER
  --sql-disk-gb N
  --cpu N
  --memory SIZE
  --backup-retention DAYS
  --custom-domain HOST
USAGE
}

die() { echo "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project) PROJECT="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --region) REGION="$2"; shift 2 ;;
    --sql-tier) SQL_TIER="$2"; shift 2 ;;
    --sql-disk-gb) SQL_DISK_GB="$2"; shift 2 ;;
    --cpu) RUN_CPU="$2"; shift 2 ;;
    --memory) RUN_MEMORY="$2"; shift 2 ;;
    --backup-retention) BACKUP_RETENTION="$2"; shift 2 ;;
    --custom-domain) CUSTOM_DOMAIN="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

[[ -n "$PROJECT" ]] || die "Choose a Google Cloud project first."
[[ "$MODE" == "easy" || "$MODE" == "advanced" ]] || die "Mode must be easy or advanced."
[[ "$BACKUP_RETENTION" -ge 7 ]] || die "Backup retention must be at least 7 days."

if [[ "$MODE" == "easy" ]]; then
  SQL_TIER="db-f1-micro"
  SQL_DISK_GB="10"
  RUN_CPU="1"
  RUN_MEMORY="512Mi"
  BACKUP_RETENTION="7"
  MIN_INSTANCES="1"
  CUSTOM_DOMAIN=""
fi

command -v gcloud >/dev/null || die "gcloud is required. Open this script in Cloud Shell."
command -v openssl >/dev/null || die "openssl is required to generate secrets on the server."

gcloud config set project "$PROJECT" >/dev/null
BILLING="$(gcloud beta billing projects describe "$PROJECT" --format='value(billingEnabled)' 2>/dev/null || true)"
[[ "$BILLING" == "True" ]] || die "Turn billing on for this project, then run the script again."

gcloud services enable \
  run.googleapis.com \
  sqladmin.googleapis.com \
  file.googleapis.com \
  secretmanager.googleapis.com \
  vpcaccess.googleapis.com \
  compute.googleapis.com \
  cloudscheduler.googleapis.com \
  cloudfunctions.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  --project "$PROJECT"

ZONE="${REGION}-a"
gcloud compute regions describe "$REGION" --project "$PROJECT" >/dev/null \
  || die "Region ${REGION} is not available in this project. Choose another region and run the script again."
gcloud compute zones describe "$ZONE" --project "$PROJECT" >/dev/null \
  || die "Region ${REGION} has no zone ${ZONE} for file storage. Choose another region and run the script again."

RUNTIME_SA="signops-runtime@${PROJECT}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "$RUNTIME_SA" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud iam service-accounts create signops-runtime --display-name "SignOps runtime" --project "$PROJECT"
fi
gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:${RUNTIME_SA}" \
  --role="roles/cloudsql.client" \
  --condition=None >/dev/null

# New projects may use a default build account that cannot build functions.
BUILD_SA="signops-build@${PROJECT}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "$BUILD_SA" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud iam service-accounts create signops-build --display-name "SignOps function build" --project "$PROJECT"
fi
for role in roles/logging.logWriter roles/artifactregistry.writer roles/storage.objectViewer; do
  gcloud projects add-iam-policy-binding "$PROJECT" \
    --member="serviceAccount:${BUILD_SA}" \
    --role="$role" \
    --condition=None >/dev/null
done

INSTANCE="signops-sql"
DB_NAME="signops"
DB_USER="signops"
# Save the password before the instance exists, so a failed create can be retried.
if gcloud secrets describe signops-db-password --project "$PROJECT" >/dev/null 2>&1; then
  DB_PASS="$(gcloud secrets versions access latest --secret=signops-db-password --project "$PROJECT")" \
    || die "The database password secret exists but could not be read. Restore signops-db-password, then run the script again."
else
  DB_PASS="$(openssl rand -hex 24)"
  printf '%s' "$DB_PASS" | gcloud secrets create signops-db-password --data-file=- --project "$PROJECT" >/dev/null
fi
if ! gcloud sql instances describe "$INSTANCE" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud sql instances create "$INSTANCE" \
    --database-version=POSTGRES_16 \
    --edition=enterprise \
    --tier="$SQL_TIER" \
    --region="$REGION" \
    --storage-size="$SQL_DISK_GB" \
    --backup-start-time=03:00 \
    --enable-point-in-time-recovery \
    --retained-backups-count="$BACKUP_RETENTION" \
    --project "$PROJECT"
fi
if ! gcloud sql users list --instance="$INSTANCE" --project "$PROJECT" --format='value(name)' | grep -qx "$DB_USER"; then
  gcloud sql users create "$DB_USER" --instance="$INSTANCE" --password="$DB_PASS" --project "$PROJECT"
fi
if ! gcloud sql databases list --instance="$INSTANCE" --project "$PROJECT" --format='value(name)' | grep -qx "$DB_NAME"; then
  gcloud sql databases create "$DB_NAME" --instance="$INSTANCE" --project "$PROJECT"
fi

gcloud sql instances patch "$INSTANCE" --backup-start-time=03:00 --enable-point-in-time-recovery --retained-backups-count="$BACKUP_RETENTION" --project "$PROJECT" --quiet

SUBNET="signops"
SUBNET_RANGE="10.30.0.0/24"
if ! gcloud compute networks subnets describe "$SUBNET" --region="$REGION" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud compute networks subnets create "$SUBNET" \
    --network=default \
    --region="$REGION" \
    --range="$SUBNET_RANGE" \
    --project "$PROJECT" \
    || die "Could not create subnet ${SUBNET} (${SUBNET_RANGE}) on the default network. That range may already be in use. Create an unused subnet named signops and run this script again."
fi
SUBNET_RANGE="$(gcloud compute networks subnets describe "$SUBNET" --region="$REGION" --format='value(ipCidrRange)' --project "$PROJECT")"
[[ -n "$SUBNET_RANGE" ]] || die "Could not read the address range of subnet ${SUBNET}."

EXPORT_FLAGS="$(mktemp)"
trap 'rm -f "$EXPORT_FLAGS"' EXIT
cat > "$EXPORT_FLAGS" <<EOF
{
  "--file-share": {
    "name": "signops",
    "capacity": "100",
    "nfs-export-options": [
      {
        "ip-ranges": ["${SUBNET_RANGE}"],
        "access-mode": "READ_WRITE",
        "squash-mode": "NO_ROOT_SQUASH"
      }
    ]
  }
}
EOF

FILESTORE="signops-files"
if ! gcloud filestore instances describe "$FILESTORE" --location="${REGION}-a" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud filestore instances create "$FILESTORE" \
    --location="${REGION}-a" \
    --tier=ZONAL \
    --performance=max-iops=2000 \
    --network=name=default \
    --flags-file="$EXPORT_FLAGS" \
    --project "$PROJECT"
else
  gcloud filestore instances update "$FILESTORE" \
    --location="${REGION}-a" \
    --flags-file="$EXPORT_FLAGS" \
    --project "$PROJECT"
fi

if gcloud secrets describe signops-setup-token --project "$PROJECT" >/dev/null 2>&1; then
  SETUP_TOKEN="$(gcloud secrets versions access latest --secret=signops-setup-token --project "$PROJECT")"
else
  SETUP_TOKEN="$(openssl rand -hex 24)"
fi
CONN="$(gcloud sql instances describe "$INSTANCE" --format='value(connectionName)' --project "$PROJECT")"
DATABASE_URL="postgresql://${DB_USER}:${DB_PASS}@/${DB_NAME}?host=/cloudsql/${CONN}"

upsert_secret() {
  local name="$1" value="$2"
  if gcloud secrets describe "$name" --project "$PROJECT" >/dev/null 2>&1; then
    printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- --project "$PROJECT" >/dev/null
  else
    printf '%s' "$value" | gcloud secrets create "$name" --data-file=- --project "$PROJECT" >/dev/null
  fi
  gcloud secrets add-iam-policy-binding "$name" \
    --member="serviceAccount:${RUNTIME_SA}" \
    --role="roles/secretmanager.secretAccessor" \
    --project "$PROJECT" >/dev/null
}

upsert_secret signops-setup-token "$SETUP_TOKEN"
upsert_secret signops-db-password "$DB_PASS"
upsert_secret signops-database-url "$DATABASE_URL"

FILESTORE_IP="$(gcloud filestore instances describe "$FILESTORE" --location="${REGION}-a" --format='value(networks[0].ipAddresses[0])' --project "$PROJECT")"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
bash "${SCRIPT_DIR}/prepare-share.sh" "$PROJECT" "${REGION}-a" "$FILESTORE_IP" "$SUBNET"

gcloud run deploy signops \
  --image="ghcr.io/darrenbell09/signops:${IMAGE_TAG}" \
  --region="$REGION" \
  --service-account="$RUNTIME_SA" \
  --min-instances="$MIN_INSTANCES" \
  --max-instances=1 \
  --cpu="$RUN_CPU" \
  --memory="$RUN_MEMORY" \
  --port=8742 \
  --no-invoker-iam-check \
  --add-cloudsql-instances="$CONN" \
  --network=default \
  --subnet="$SUBNET" \
  --add-volume="name=data,type=nfs,location=${FILESTORE_IP}:/signops" \
  --add-volume-mount="volume=data,mount-path=/app/data" \
  --set-secrets="SIGNOPS_SETUP_TOKEN=signops-setup-token:latest,DATABASE_URL=signops-database-url:latest" \
  --set-env-vars="SIGNOPS_TRUSTED_PROXIES=169.254.0.0/16" \
  --project "$PROJECT"

URL="$(gcloud run services describe signops --region="$REGION" --format='value(status.url)' --project "$PROJECT")"
gcloud run services update signops --region="$REGION" --update-env-vars="PUBLIC_BASE_URL=${URL},SIGNOPS_TRUSTED_PROXIES=169.254.0.0/16" --project "$PROJECT" >/dev/null
echo "HTTPS address: ${URL}"
echo "Setup code: ${SETUP_TOKEN}"

BACKUP_SA="signops-backup@${PROJECT}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "$BACKUP_SA" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud iam service-accounts create signops-backup --display-name "SignOps Filestore backup" --project "$PROJECT"
fi
BACKUP_ROLE="signopsFilestoreBackup"
BACKUP_PERMISSIONS="file.backups.create,file.backups.get,file.instances.get,file.operations.get"
if gcloud iam roles describe "$BACKUP_ROLE" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud iam roles update "$BACKUP_ROLE" --project "$PROJECT" --permissions="$BACKUP_PERMISSIONS" >/dev/null
else
  gcloud iam roles create "$BACKUP_ROLE" \
    --project "$PROJECT" \
    --title "SignOps Filestore backup" \
    --permissions="$BACKUP_PERMISSIONS" >/dev/null
fi
gcloud projects remove-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:${BACKUP_SA}" \
  --role="roles/file.editor" \
  --condition=None >/dev/null 2>&1 || true
remaining_editor="$(gcloud projects get-iam-policy "$PROJECT" \
  --flatten="bindings[].members" \
  --filter="bindings.role=roles/file.editor AND bindings.members=serviceAccount:${BACKUP_SA}" \
  --format="value(bindings.role)")"
[[ -z "$remaining_editor" ]] || die "The backup account still has roles/file.editor. Remove that role and run this script again."
gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:${BACKUP_SA}" \
  --role="projects/${PROJECT}/roles/${BACKUP_ROLE}" \
  --condition=None >/dev/null

SCHEDULER_SA="signops-scheduler@${PROJECT}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "$SCHEDULER_SA" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud iam service-accounts create signops-scheduler --display-name "SignOps backup scheduler" --project "$PROJECT"
fi

gcloud functions deploy signops-filestore-backup \
  --gen2 \
  --runtime=python312 \
  --region="$REGION" \
  --source="${SCRIPT_DIR}/filestore-backup" \
  --entry-point=create_backup \
  --trigger-http \
  --no-allow-unauthenticated \
  --service-account="$BACKUP_SA" \
  --build-service-account="projects/${PROJECT}/serviceAccounts/${BUILD_SA}" \
  --set-env-vars="PROJECT_ID=${PROJECT},BACKUP_REGION=${REGION},INSTANCE_LOCATION=${REGION}-a,INSTANCE_NAME=${FILESTORE},SHARE_NAME=signops" \
  --project "$PROJECT"

gcloud run services add-iam-policy-binding signops-filestore-backup \
  --region="$REGION" \
  --member="serviceAccount:${SCHEDULER_SA}" \
  --role="roles/run.invoker" \
  --project "$PROJECT" >/dev/null

FUNCTION_URL="$(gcloud functions describe signops-filestore-backup --region="$REGION" --gen2 --format='value(serviceConfig.uri)' --project "$PROJECT")"
if ! gcloud scheduler jobs describe signops-filestore-backup --location="$REGION" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud scheduler jobs create http signops-filestore-backup \
    --location="$REGION" \
    --schedule="0 4 * * *" \
    --uri="$FUNCTION_URL" \
    --http-method=POST \
    --oidc-service-account-email="$SCHEDULER_SA" \
    --oidc-token-audience="$FUNCTION_URL" \
    --project "$PROJECT"
fi

BACKUP_NAME="signops-$(date +%Y%m%d-%H%M%S)"
gcloud filestore backups create "$BACKUP_NAME" \
  --instance="$FILESTORE" \
  --file-share=signops \
  --instance-location="${REGION}-a" \
  --region="$REGION" \
  --project "$PROJECT"

echo "Filestore address for assets: ${FILESTORE_IP}:/signops"
echo "HTTPS address: ${URL}"
echo "Setup code: ${SETUP_TOKEN}"
if [[ -n "$CUSTOM_DOMAIN" ]]; then
  echo "Custom domain ${CUSTOM_DOMAIN} needs DNS and a load balancer after first run."
fi
echo "Save the setup code in a password manager. Open the HTTPS address and finish setup."
