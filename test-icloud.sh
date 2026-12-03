#!/bin/bash
set -uo pipefail

APPLE_ID=evangrissinollb@gmail.com
SPIKE=~/icloud-spike
IMAGE=python:3.12-slim
mkdir -p "$SPIKE"

ICLOUDPD_IN_CONTAINER='
pip -q install --root-user-action ignore --disable-pip-version-check icloudpd==1.35.0 >/dev/null || exit 99
if [ -n "${ICLOUD_PASSWORD:-}" ]; then set -- "$@" --password "$ICLOUD_PASSWORD"; fi
icloudpd "$@"
echo "exit=$?"
'

run_icloudpd() {
  local step=$1 with_password=$2; shift 2
  local log="$SPIKE/$step.log"
  local env_flags=()
  if [ "$with_password" = yes ]; then env_flags=(-e ICLOUD_PASSWORD); fi
  echo "===== $step  $(date -Is)" | tee "$log"
  docker run --rm -i "${env_flags[@]}" -v "$SPIKE":/data "$IMAGE" sh -c "$ICLOUDPD_IN_CONTAINER" icloudpd \
    --username "$APPLE_ID" --cookie-directory /data/session --log-level debug \
    --password-provider parameter "$@" </dev/null 2>&1 | tee -a "$log"
}

echo "Step 2 needs the Apple ID password. It is passed to the container as an environment variable, never written to disk."
read -rsp "iCloud password: " ICLOUD_PASSWORD; echo
export ICLOUD_PASSWORD

DOWNLOAD=(--directory /data/photos --recent 20 --size adjusted
          --live-photo-mov-filename-policy original --folder-structure "{:%Y/%m}")

run_icloudpd step2-password-no-2fa yes "${DOWNLOAD[@]}"
run_icloudpd step3-session-only no "${DOWNLOAD[@]}"

echo
echo "Logs: $SPIKE/step2-password-no-2fa.log  $SPIKE/step3-session-only.log"
find "$SPIKE/photos" -type f 2>/dev/null | head -40
