#!/usr/bin/env bash
# Set Filestore ownership for the SignOps container user.
# Cloud Shell cannot mount the share's private IP, so this runs on a short-lived VM.
# Serial port output is readable only while the VM is running.

set -euo pipefail

PROJECT="${1:-}"
ZONE="${2:-}"
FILESTORE_IP="${3:-}"
SUBNET="${4:-}"

die() { echo "$*" >&2; exit 1; }

[[ -n "$PROJECT" && -n "$ZONE" && -n "$FILESTORE_IP" && -n "$SUBNET" ]] || die "Usage: prepare-share.sh PROJECT ZONE FILESTORE_IP SUBNET"

VM="signops-share-init"
STARTUP="$(mktemp)"
cleanup() {
  local status=$?
  rm -f "$STARTUP"
  if gcloud compute instances describe "$VM" --zone="$ZONE" --project="$PROJECT" >/dev/null 2>&1; then
    if ! gcloud compute instances delete "$VM" --zone="$ZONE" --project="$PROJECT" --quiet; then
      echo "Could not delete ${VM}. Delete that VM before using SignOps." >&2
      exit 1
    fi
  fi
  exit "$status"
}
trap cleanup EXIT

cat > "$STARTUP" <<EOF
#!/bin/bash
set -euxo pipefail
apt-get update -qq
apt-get install -y -qq nfs-common
mkdir -p /mnt/signops
mount -o nolock ${FILESTORE_IP}:/signops /mnt/signops
chown 10001:10001 /mnt/signops
chmod 750 /mnt/signops
umount /mnt/signops
echo SIGNOPS_SHARE_READY
EOF

if gcloud compute instances describe "$VM" --zone="$ZONE" --project="$PROJECT" >/dev/null 2>&1; then
  gcloud compute instances delete "$VM" --zone="$ZONE" --project="$PROJECT" --quiet
fi

gcloud compute instances create "$VM" \
  --project="$PROJECT" \
  --zone="$ZONE" \
  --machine-type=e2-micro \
  --image-family=debian-12 \
  --image-project=debian-cloud \
  --network=default \
  --subnet="$SUBNET" \
  --no-service-account \
  --no-scopes \
  --max-run-duration=30m \
  --instance-termination-action=DELETE \
  --metadata-from-file=startup-script="$STARTUP"

ready=0
serial=""
for _ in $(seq 1 60); do
  status="$(gcloud compute instances describe "$VM" --zone="$ZONE" --project="$PROJECT" --format='value(status)')"
  if [[ "$status" == "RUNNING" ]]; then
    serial="$(gcloud compute instances get-serial-port-output "$VM" --zone="$ZONE" --project="$PROJECT" || true)"
    if echo "$serial" | grep -q "SIGNOPS_SHARE_READY"; then
      ready=1
      break
    fi
  fi
  sleep 10
done

[[ "$ready" -eq 1 ]] || die "Filestore ownership setup did not finish. ${serial}"
