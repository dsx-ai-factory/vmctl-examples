#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
example_dir=$(cd -- "$(dirname -- "$0")/../.." && pwd)
source <(sed -n '/^wait_for_virtual_hardware_consumers() {/,/^}/p' "$example_dir/provision-dpf.sh")
namespace=dpf-operator-system
wait_seconds=1
wait_for_dpu_daemonset() { printf '%s\n' "$2"; }
dpu_kube() {
  case "$1 $2" in
    'get daemonset/'*) printf '%s\n' '{"spec":{"template":{"spec":{"containers":[{"name":"native","volumeMounts":[]}],"volumes":[]}}}}';;
    'rollout status') return "${rollout_status:-0}";;
    *) echo "Unexpected Kubernetes mutation: $*" >&2; return 99;;
  esac
}
wait_for_virtual_hardware_consumers
rollout_status=37
if wait_for_virtual_hardware_consumers; then
  echo 'Failed upstream rollout was accepted' >&2
  exit 1
else
  test "$?" -eq 37
fi
source <(sed -n '/^wait_for_dpu_rollout() {/,/^}/p' "$example_dir/provision-dpf.sh")
rollout_status=0
wait_for_dpu_rollout app.kubernetes.io/name=hbn HBN
rollout_status=37
if wait_for_dpu_rollout app.kubernetes.io/name=hbn HBN; then
  echo 'Failed HBN rollout was accepted' >&2; exit 1
else
  test "$?" -eq 37
fi
echo 'Stock hardware consumers need no custom mounts; rollout failures propagate.'

repo_root=$(cd -- "$example_dir/../.." && pwd)
if rg -n 'dpu-hardware-chart|configure_hardware_chart' \
  "$repo_root/library/nico/lab/build/Image.pkr.hcl" \
  "$repo_root/library/nico/lab/build/finalize.sh" \
  "$repo_root/library/nico/lab/build/first-boot.sh"; then
  echo 'Lab still installs or selects a custom hardware chart' >&2; exit 1
fi
echo 'RDMA namespace configuration is persistent and OS-owned.'

source <(sed -n '/^wait_for_multus_crd() {/,/^}/p' "$example_dir/provision-dpf.sh")
dpu_kube() {
  [[ "$1 $2" == 'get crd/network-attachment-definitions.k8s.cni.cncf.io' ]] || return 99
  printf '%s\n' "$crd_json"
}
crd_json='{"status":{"conditions":[{"type":"Established","status":"True"}]}}'
wait_for_multus_crd
crd_json='{"status":{"conditions":[{"type":"Established","status":"False"}]}}'
if wait_for_multus_crd; then
  echo 'Unestablished CRD accepted' >&2; exit 1
fi
echo 'Multus readiness never mutates Argo Applications.'
