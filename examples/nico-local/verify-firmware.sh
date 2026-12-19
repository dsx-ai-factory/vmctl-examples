#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT

set -eu

example_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$example_dir/topology.sh"
repo_root=$(CDPATH= cd -- "$example_dir/../.." && pwd)
VM_BIN=${VM_BIN:-$(command -v vm || true)}
BMC_USERNAME=${NICO_LOCAL_BMC_USERNAME:-root}
BMC_PASSWORD=${NICO_LOCAL_BMC_PASSWORD:-0penBmc}
BMC_WAIT_SECONDS=${NICO_LOCAL_BMC_WAIT_SECONDS:-300}
BMC_RETRY_DELAY_SECONDS=${NICO_LOCAL_BMC_RETRY_DELAY_SECONDS:-5}

for duration in "$BMC_WAIT_SECONDS" "$BMC_RETRY_DELAY_SECONDS"; do
  case $duration in ''|*[!0-9]*|0*)
    echo 'BMC wait and retry durations must be positive decimal seconds' >&2
    exit 2 ;;
  esac
done

command -v jq >/dev/null 2>&1 || {
  echo "jq is required to verify NICo BMC firmware" >&2
  exit 1
}

pin=$repo_root/examples/rshim/stock-bfb.json
expected_uefi=$(jq -er '.versions.uefi | select(type == "string" and length > 0)' "$pin")
expected_bsp=$(jq -er '.versions.bsp | select(type == "string" and length > 0)' "$pin")

check_inventory() {
  bmc=$1
  inventory_id=$2
  expected=$3
  url="https://127.0.0.1/redfish/v1/UpdateService/FirmwareInventory/$inventory_id"
  deadline=$(( $(date +%s) + BMC_WAIT_SECONDS ))
  while :; do
    remaining=$((deadline - $(date +%s)))
    if [ "$remaining" -le 0 ]; then
      echo "$bmc did not expose $inventory_id within ${BMC_WAIT_SECONDS}s" >&2
      exit 1
    fi
    budget=$remaining
    [ "$budget" -le 30 ] || budget=30
    if document=$(
      timeout --kill-after=1s "${budget}s" "$VM_BIN" shell "$bmc" -- \
        curl --fail --silent --show-error --insecure \
          --user "$BMC_USERNAME:$BMC_PASSWORD" "$url" 2>/dev/null
    ) && [ "$(date +%s)" -lt "$deadline" ]; then
      break
    fi
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "$bmc did not expose $inventory_id within ${BMC_WAIT_SECONDS}s" >&2
      exit 1
    fi
    remaining=$((deadline - $(date +%s)))
    delay=$BMC_RETRY_DELAY_SECONDS
    [ "$delay" -le "$remaining" ] || delay=$remaining
    [ "$delay" -le 0 ] || sleep "$delay"
  done
  actual=$(printf '%s\n' "$document" | jq -er '.Version')
  [ "$actual" = "$expected" ] || {
    echo "$bmc reported $inventory_id version $actual; expected $expected" >&2
    exit 1
  }
}

for number in $host_numbers; do
  bmc="nico-local-dpf-host-bmc-$number"
  if [ "$NICO_LOCAL_HARDWARE" = mixed ] && [ "$number" = 1 ]; then
    check_inventory "$bmc" BMC_Firmware BF4-26.04-5
    check_inventory "$bmc" DPU_UEFI 26050405
    check_inventory "$bmc" Bluefield_FW_ERoT 02.00.0040.0000_n05
    check_inventory "$bmc" DPU_NIC 82.48.1628
    continue
  fi
  check_inventory "$bmc" BMC_Firmware BF-25.10-20
  check_inventory "$bmc" DPU_UEFI "$expected_uefi"
  check_inventory "$bmc" DPU_BSP "$expected_bsp"
  check_inventory "$bmc" Bluefield_FW_ERoT 00.02.0195.0000_n02
  check_inventory "$bmc" DPU_NIC 32.47.2682
done

profile=stock-rshim
[ "$NICO_LOCAL_HARDWARE" != mixed ] || profile=mixed
echo "all host BMC views report the $profile modeled BlueField firmware tuple"
