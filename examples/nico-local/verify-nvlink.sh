#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Waits until NICo has partitioned the tenant's GPUs over NVLink, end to end:
#
#   1. NICo reports the switch tray Ready with its fabric manager configured
#      (CONTROL_PLANE_STATE_CONFIGURED) and the NVLink rack Ready, and its
#      NVLink monitor recorded the switch's NVLink domain;
#   2. the switch's NMX controller holds one partition with exactly the GPUs
#      of the tenant's hosts (hosts 1 and 2, configure-tenant.sh), which NICo
#      created for the VPC's NVLink logical partition;
#   3. on each tenant host, nvidia-smi reports every GPU's fabric completed,
#      in that partition's clique and the NVLink domain's cluster UUID: state
#      the switch sent to each GPU over its own NVLink.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
. "$example_dir/topology.sh"
VM_BIN=${VM_BIN:-vm}
export VM_BIN
timeout_seconds=${NICO_LOCAL_NVLINK_WAIT_SECONDS:-3600}
interval_seconds=${NICO_LOCAL_NVLINK_INTERVAL:-30}
tenant_hosts=(1 2)

[[ $NICO_LOCAL_NVLINK == true ]] || {
  echo 'the rendered stack has no NVLink rack; render it with NICO_LOCAL_NVLINK=true' >&2
  exit 2
}

work_dir=$(mktemp -d "${TMPDIR:-/tmp}/nico-local-nvlink-verify.XXXXXX")
trap 'rm -rf -- "$work_dir"' EXIT
cat >"$work_dir/status.sh" <<'SCRIPT'
"$cli" rack show
for id in $("$cli" switch show | awk -F '|' '$3 ~ /NVLOCAL-SW-0/ { gsub(/ /, "", $2); print $2 }'); do
  "$cli" switch show "$id"
done
SCRIPT

# The NVLink domain NICo recorded for the switch: only its NVLink monitor
# writes it, after a successful NMX-C Hello.
domain_uuid() {
  "$VM_BIN" shell nico-local-dpf-nico -- sudo /snap/bin/microk8s kubectl exec -n postgres \
    nico-pg-cluster-0 -c postgres -- psql -U postgres -d nico_system_nico -Atc \
    "select coalesce(nvlink_domain_uuid::text, '') from switches where deleted is null"
}

# The fabric GUIDs of a tenant host's GPUs, from the switch inventory.
host_uids() {
  python3 - "$example_dir/output/stack.yaml" "$1" <<'PYTHON'
import json, sys, yaml
stack = yaml.safe_load(open(sys.argv[1]))
inventory = json.loads(stack["vms"]["nico-local-dpf-nvswitch"]["env"]["NVSWITCH_INVENTORY_JSON"]["value"])
node = next(node for node in inventory["compute_nodes"] if node["slot_number"] == int(sys.argv[2]))
print("\n".join(gpu["uid"] for gpu in node["gpus"]))
PYTHON
}

# Each GPU's nvidia-smi -q fabric section on a host, one line per GPU:
# "<fabric GUID> <state> <clique> <cluster uuid>", the state lowercased
# without spaces.
host_fabric() {
  "$VM_BIN" shell "nico-local-dpf-host-$1" -- sh -ceu '
    nvidia-smi --query-gpu=index,platform.gpu_fabric_guid --format=csv,noheader |
      while IFS=", " read -r index guid; do
        nvidia-smi -q -i "$index" | awk -F" : " -v guid="$guid" "
          /^    Fabric\$/ {inside = 1; next}
          inside && /^    [^ ]/ {inside = 0}
          inside && \$1 ~ /^ +State +\$/ {state = tolower(\$2); gsub(/[ _]/, \"\", state)}
          inside && \$1 ~ /CliqueId/ {clique = \$2}
          inside && \$1 ~ /ClusterUUID/ {uuid = \$2}
          END {print tolower(guid), state, clique, uuid}"
      done'
}

check() {
  local status domain partitions expected line line_id id name uids host fabric
  local partition_name guid state clique uuid
  status=$(bash "$example_dir/nico-admin.sh" nvlink-status "$work_dir/status.sh" 2>&1) || {
    printf 'switch status query failed\n%s\n' "$status"
    return 1
  }
  if ! grep -q 'Controller State : {"state":"ready"}' <<<"$status" ||
      ! grep -q 'Info   : CONTROL_PLANE_STATE_CONFIGURED' <<<"$status" ||
      ! grep -Eq '\| nico-local-nvlink-rack +\| nico-local-nvlink-rack +\| Ready +\|' <<<"$status"; then
    echo 'waiting: switch Ready with its fabric manager configured, and the rack Ready'
    return 1
  fi
  domain=$(domain_uuid) || { echo 'cannot read the recorded NVLink domain'; return 1; }
  [[ -n $domain ]] || { echo 'waiting: NICo has not recorded the NVLink domain'; return 1; }

  expected=$(for host in "${tenant_hosts[@]}"; do host_uids "$host"; done | sort | paste -sd, -)
  partitions=$("$VM_BIN" shell nico-local-dpf-nvswitch -- sudo nmxc list) || {
    echo 'cannot list the switch partitions'
    return 1
  }
  id=
  while IFS=$'\t' read -r line_id name uids; do
    if [[ $(tr , '\n' <<<"$uids" | sort | paste -sd, -) == "$expected" ]]; then
      id=$line_id
      partition_name=$name
    fi
  done <<<"$partitions"
  [[ -n $id ]] || {
    printf 'waiting: no switch partition holds exactly the tenant GPUs\n%s\n' "$partitions"
    return 1
  }

  for host in "${tenant_hosts[@]}"; do
    fabric=$(host_fabric "$host") || { echo "cannot read nvidia-smi on host $host"; return 1; }
    while read -r line; do
      read -r guid state clique uuid <<<"$line"
      if [[ $state != completed || $clique != "$id" || $uuid != "$domain" ]]; then
        printf 'waiting: host %s GPU %s fabric is %s, clique %s, cluster %s\n' \
          "$host" "$guid" "$state" "$clique" "$uuid"
        return 1
      fi
    done <<<"$fabric"
    [[ $(wc -l <<<"$fabric") == 4 ]] || { echo "host $host does not report four GPUs"; return 1; }
  done
  printf 'NVLink domain %s: switch partition %s (%s) holds the tenant GPUs\n' "$domain" "$id" "$partition_name"
  for host in "${tenant_hosts[@]}"; do
    printf 'host %s nvidia-smi: every GPU completed in clique %s, cluster %s\n' "$host" "$id" "$domain"
  done
}

deadline=$((SECONDS + timeout_seconds))
until check; do
  if (( SECONDS >= deadline )); then
    printf 'NICo did not partition the tenant GPUs over NVLink within %ss\n' "$timeout_seconds" >&2
    exit 1
  fi
  sleep "$interval_seconds"
done
