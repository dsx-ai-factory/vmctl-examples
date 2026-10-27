#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Waits until NICo has taken the lab's switch tray all the way:
#
#   1. the switch is Ready with its fabric manager status
#      CONTROL_PLANE_STATE_CONFIGURED, after switch discovery, RMS certificate
#      installation and rack maintenance (fabric manager configuration);
#   2. the rack is Ready;
#   3. NICo's NVLink monitor has reached the switch's NMX controller over mTLS
#      and recorded the NVLink domain UUID it reports.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
VM_BIN=${VM_BIN:-vm}
timeout_seconds=${NVLINK_SWITCH_VERIFY_SECONDS:-3600}
interval_seconds=${NVLINK_SWITCH_VERIFY_INTERVAL:-30}

work_dir=$(mktemp -d "${TMPDIR:-/tmp}/nvlink-verify.XXXXXX")
trap 'rm -rf -- "$work_dir"' EXIT
cat >"$work_dir/status.sh" <<'SCRIPT'
"$cli" rack show
for id in $("$cli" switch show | awk -F '|' '$3 ~ /NVLAB-SW-0/ { gsub(/ /, "", $2); print $2 }'); do
  "$cli" switch show "$id"
done
SCRIPT

# The NVLink domain UUID NICo recorded for the switch, which only the NVLink
# monitor writes, after a successful NMX-C Hello.
domain_uuid() {
  "$VM_BIN" shell nico -- sudo /snap/bin/microk8s kubectl exec -n postgres \
    nico-pg-cluster-0 -c postgres -- psql -U postgres -d nico_system_nico -Atc \
    "select coalesce(nvlink_domain_uuid::text, '') from switches where deleted is null" 2>/dev/null
}

deadline=$((SECONDS + timeout_seconds))
while :; do
  if status=$(bash "$example_dir/nico-admin.sh" status "$work_dir/status.sh" 2>&1); then
    ready=false
    if grep -q 'Controller State : {"state":"ready"}' <<<"$status" \
        && grep -q 'Info   : CONTROL_PLANE_STATE_CONFIGURED' <<<"$status" \
        && grep -Eq '\| nvlink-lab-rack +\| nvlink-lab-rack +\| Ready +\|' <<<"$status"; then
      ready=true
    fi
    domain=$(domain_uuid || true)
    if $ready && [[ -n "$domain" ]]; then
      printf '%s\n' "$status"
      printf 'switch Ready, fabric configured, rack Ready; NVLink domain %s\n' "$domain"
      exit 0
    fi
    printf 'waiting: switch and rack Ready with fabric configured: %s; NVLink domain: %s\n' \
      "$ready" "${domain:-not yet}"
  else
    printf 'status query failed; retrying\n%s\n' "$status" >&2
  fi
  if (( SECONDS >= deadline )); then
    printf '%s\n' "${status:-}"
    printf 'the switch tray did not reach Ready with an NVLink domain within %ss\n' "$timeout_seconds" >&2
    exit 1
  fi
  sleep "$interval_seconds"
done
