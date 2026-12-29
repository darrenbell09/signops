#!/usr/bin/env bash
# Set Filestore ownership for the SignOps container user.
# Cloud Shell cannot mount the share's private IP, so this runs on a short-lived VM.

set -euo pipefail

PROJECT="${1:-}"
ZONE="${2:-}"
FILESTORE_IP="${3:-}"

die() { echo "$*" >&2; exit 1; }

[[ -n "$PROJECT" && -n "$ZONE" && -n "$FILESTORE_IP" ]] || die "Usage: prepare-share.sh PROJECT ZONE FILESTORE_IP"

VM="signops-share-init"
STARTUP="$(mktemp)"
trap 'rm -f "$STARTUP"' EXIT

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
shutdown -h now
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
  --subnet=default \
  --metadata-from-file=startup-script="$STARTUP"

ready=0
for _ in $(seq 1 60); do
  status="$(gcloud compute instances describe "$VM" --zone="$ZONE" --project="$PROJECT" --format='value(status)')"
  if [[ "$status" == "TERMINATED" ]]; then
    ready=1
    break
  fi
  sleep 10
done

serial="$(gcloud compute instances get-serial-port-output "$VM" --zone="$ZONE" --project="$PROJECT" || true)"
gcloud compute instances delete "$VM" --zone="$ZONE" --project="$PROJECT" --quiet

[[ "$ready" -eq 1 ]] || die "Filestore ownership setup did not finish. ${serial}"
echo "$serial" | grep -q "chown 10001:10001" || die "Filestore ownership setup did not chown the share."
