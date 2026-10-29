#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Walks the lab's eight GPUs through NMX-C partitions spanning both compute
# trays, and checks after each change that every GPU's own nvidia-smi -q
# reports what the switch told it over its NVLink: fabric state, clique (the
# partition) and cluster UUID (the switch's NVLink domain).
#
#   1. A factory switch holds every GPU in the default partition 32766.
#   2. Two tenants: modules 1-2 of both trays, and modules 3-4 of both trays.
#   3. Deleting the first tenant's partition detaches its four GPUs.
#
# The partitions are created from the fabric GUIDs nvidia-smi reports on each
# tray, as a fabric manager learns them from host discovery.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
VM_BIN=${VM_BIN:-vm}
export VM_BIN
nmxc() { "$example_dir/nmxc.sh" "$@"; }
trays=(1 2)

# fabric <tray>: one line per GPU, "<module> <fabric guid> <state> <clique>
# <cluster uuid>", the state lowercased without spaces.
fabric() {
  "$VM_BIN" shell "compute-$1" -- sh -ceu '
    nvidia-smi --query-gpu=index,platform.module_id,platform.gpu_fabric_guid --format=csv,noheader |
      while IFS=", " read -r index module guid; do
        nvidia-smi -q -i "$index" | awk -F" : " -v module="$module" -v guid="$guid" "
          /^    Fabric\$/ {inside = 1; next}
          inside && /^    [^ ]/ {inside = 0}
          inside && \$1 ~ /^ +State +\$/ {state = tolower(\$2); gsub(/[ _]/, \"\", state)}
          inside && \$1 ~ /CliqueId/ {clique = \$2}
          inside && \$1 ~ /ClusterUUID/ {uuid = \$2}
          END {print module, tolower(guid), state, clique, uuid}"
      done | sort -n'
}

# expect <description> <rule>: wait until every GPU of both trays satisfies
# <rule>, a function of (tray, module, state, clique, uuid) that returns 0.
expect() {
  local description=$1 rule=$2 tray line module guid state clique uuid ok
  for _ in $(seq 30); do
    ok=true
    for tray in "${trays[@]}"; do
      while read -r module guid state clique uuid; do
        "$rule" "$tray" "$module" "$state" "$clique" "$uuid" || ok=false
      done < <(fabric "$tray")
    done
    if $ok; then
      printf '%s\n' "$description"
      for tray in "${trays[@]}"; do
        fabric "$tray" | sed "s/^/  compute-$tray GPU module /"
      done
      return 0
    fi
    sleep 1
  done
  printf 'GPUs did not follow the partitions: %s\n' "$description" >&2
  for tray in "${trays[@]}"; do
    fabric "$tray" | sed "s/^/  compute-$tray GPU module /" >&2
  done
  return 1
}

# The fabric GUIDs of the given modules on both trays.
guids() {
  local tray
  for tray in "${trays[@]}"; do
    fabric "$tray" | awk -v modules=" $* " 'index(modules, " " $1 " ") {print $2}'
  done
}

partition_id() { nmxc list | awk -F '\t' -v name="$1" '$2 == name {print $1}'; }

domain=
same_domain() {
  [[ -n $5 && $5 != N/A ]] || return 1
  domain=${domain:-$5}
  [[ $5 == "$domain" ]]
}

# 1. Factory state, when the switch still has its default partition.
if nmxc list | grep -q $'^32766\t'; then
  factory() { [[ $3 == completed && $4 == 32766 ]] && same_domain "$@"; }
  expect "factory default: every GPU completed in partition 32766" factory
fi
nmxc list | awk -F '\t' '{print $1}' | while read -r id; do
  [[ -z $id ]] || nmxc delete "$id" >/dev/null
done

# 2. Two tenants, each spanning both trays.
nmxc create tenant-a $(guids 1 2) >/dev/null
nmxc create tenant-b $(guids 3 4) >/dev/null
a=$(partition_id tenant-a)
b=$(partition_id tenant-b)
tenants() {
  local want=$a
  (($2 <= 2)) || want=$b
  [[ $3 == completed && $4 == "$want" ]] && same_domain "$@"
}
expect "tenant-a ($a): modules 1-2 of both trays; tenant-b ($b): modules 3-4" tenants

# 3. Deleting tenant-a detaches its GPUs; tenant-b's stay.
nmxc delete "$a" >/dev/null
after_delete() {
  if (($2 <= 2)); then
    [[ $3 == notstarted ]]
  else
    [[ $3 == completed && $4 == "$b" ]] && same_domain "$@"
  fi
}
expect "tenant-a deleted: modules 1-2 not started, tenant-b ($b) unchanged" after_delete

echo "nvidia-smi on both trays follows the switch's NMX-C partitions over each GPU's NVLink"
