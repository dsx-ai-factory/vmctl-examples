#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT

set -eu

example_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$example_dir/topology.sh"
repo_root=$(CDPATH= cd -- "$example_dir/../.." && pwd)
VM_BIN=${VM_BIN:-$(command -v vm || true)}
number=${1:-1}
BMC_USERNAME=${NICO_LOCAL_BMC_USERNAME:-root}
BMC_PASSWORD=${NICO_LOCAL_BMC_PASSWORD:-0penBmc}
case "$number" in [1-7]) ;; *) exit 2 ;; esac
[ "$number" -le "$NICO_LOCAL_HOST_COUNT" ]
bmc="nico-local-dpf-host-bmc-$number"
target="nico-local-dpf-dpu-$number"

generation() {
  "$VM_BIN" inspect "nico-local-dpf-$1-$number" | jq -er '.runtime.generation'
}
host_before=$(generation host)
dpu_before=$(generation dpu)
dpu_bmc_before=$(generation dpu-bmc)
bmc_before=$(generation host-bmc)
system_uri=$("$VM_BIN" shell "$bmc" -- curl -kfsS --user "$BMC_USERNAME:$BMC_PASSWORD" \
  https://127.0.0.1/redfish/v1/Systems | jq -er '.Members | select(length == 1) | .[0]."@odata.id"')
before=$(timeout --kill-after=5s 30s "$VM_BIN" shell "$target" -- cat /proc/sys/kernel/random/boot_id)
timeout --kill-after=5s 185s "$VM_BIN" shell "$bmc" -- \
  curl --fail --silent --show-error --insecure \
    --user "$BMC_USERNAME:$BMC_PASSWORD" \
    --header 'Content-Type: application/json' \
    --request POST \
    --data '{"ResetType":"FullPowerCycle"}' \
    "https://127.0.0.1$system_uri/Actions/ComputerSystem.Reset" >/dev/null

[ "$(generation host)" != "$host_before" ]
[ "$(generation dpu)" != "$dpu_before" ]
[ "$(generation dpu-bmc)" != "$dpu_bmc_before" ]
[ "$(generation host-bmc)" = "$bmc_before" ]

for attempt in $(seq 1 120); do
  if after=$(timeout --kill-after=5s 30s "$VM_BIN" shell "$target" -- cat /proc/sys/kernel/random/boot_id 2>/dev/null) &&
    [ "$after" != "$before" ]; then
    for report_attempt in $(seq 1 60); do
      if timeout --kill-after=5s 30s "$VM_BIN" shell "$target" -- sudo sh -ec '
          systemctl is-active --quiet ovs-vswitchd.service
          for port in p0 p1 hostpf0; do
            ofport=$(ovs-vsctl --timeout=2 get Interface "$port" ofport)
            case "$ofport" in ""|*[!0-9]*) exit 1;; esac
            [ "$ofport" -gt 0 ]
            port_error=$(ovs-vsctl --timeout=2 get Interface "$port" error)
            case "$port_error" in "[]"|\"\") ;; *) exit 1;; esac
          done
      ' 2>/dev/null; then
        echo "$target rebooted through its NICo-facing Redfish BMC and restored native DOCA ports"
        exit 0
      fi
      sleep 2
    done
    echo "$target rebooted but its NICo hardware boundary did not recover" >&2
    exit 1
  fi
  sleep 2
done
echo "$target did not obtain a new boot ID after the Redfish FullPowerCycle" >&2
exit 1
