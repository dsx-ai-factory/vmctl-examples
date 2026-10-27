#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Waits until NICo has discovered every host listed in NICO_LOCAL_GPU_HOSTS
# with the four GPUs of its simulated GB200 tray, as Scout's nvidia-smi query
# reported them: GB200 names, the tray's platform info (render-stack.py),
# module IDs 1 to 4 and distinct non-zero fabric GUIDs.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
. "$example_dir/topology.sh"
VM_BIN=${VM_BIN:-vm}
timeout_seconds=${NICO_LOCAL_GPU_WAIT_SECONDS:-3600}
interval_seconds=${NICO_LOCAL_GPU_INTERVAL:-30}
gpu_hosts=${NICO_LOCAL_GPU_HOSTS:?Set NICO_LOCAL_GPU_HOSTS to the hosts rendered with simulated GPUs}

# The GPUs NICo stored from Scout's discovery of the host with this serial.
discovered_gpus() {
  "$VM_BIN" shell nico-local-dpf-nico -- sudo /snap/bin/microk8s kubectl exec -n postgres \
    nico-pg-cluster-0 -c postgres -- psql -U postgres -d nico_system_nico -Atc \
    "select coalesce(topology->'discovery_data'->'Info'->'gpus', '[]'::jsonb)
       from machine_topologies
      where topology->'discovery_data'->'Info'->'dmi_data'->>'product_serial' = '$1'"
}

check_host() {
  local number=$1 serial gpus
  serial=$(printf '020000%02x0004' "$number")
  gpus=$(discovered_gpus "$serial") || return 1
  [[ -n $gpus ]] || { printf 'host %s (%s): not discovered yet\n' "$number" "$serial"; return 1; }
  if ! jq -e --argjson slot "$number" --argjson tray "$((number - 1))" '
      length == 4
      and all(.[]; (.name | test("GB200"))
        and .platform_info.chassis_serial == "NVLOCAL-RACK-1"
        and .platform_info.slot_number == $slot
        and .platform_info.tray_index == $tray
        and .platform_info.host_id == 1
        and (.platform_info.fabric_guid | test("^0x[0-9a-f]{16}$"))
        and .platform_info.fabric_guid != "0x0000000000000000")
      and ([.[].platform_info.module_id] | sort) == [1, 2, 3, 4]
      and ([.[].platform_info.fabric_guid] | unique | length) == 4
    ' <<<"$gpus" >/dev/null; then
    printf 'host %s (%s): discovered GPUs do not match its simulated tray\n%s\n' \
      "$number" "$serial" "$(jq -c . <<<"$gpus")"
    return 1
  fi
  printf 'host %s (%s): NICo recorded 4 GB200 GPUs\n' "$number" "$serial"
  jq -r '.[] | "  \(.pci_bus_id) module \(.platform_info.module_id) fabric GUID \(.platform_info.fabric_guid)"' <<<"$gpus"
}

deadline=$((SECONDS + timeout_seconds))
while :; do
  all=true
  for number in ${gpu_hosts//,/ }; do
    check_host "$number" || all=false
  done
  $all && exit 0
  if (( SECONDS >= deadline )); then
    printf 'NICo did not record the simulated GPUs within %ss\n' "$timeout_seconds" >&2
    exit 1
  fi
  sleep "$interval_seconds"
done
