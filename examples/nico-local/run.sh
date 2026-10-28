#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail

[[ "$#" -le 1 ]] || {
  echo "usage: $0 [NICO_VERSION]" >&2
  exit 2
}

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
. "$example_dir/progress.sh"
nico_timed_stage prepare "$example_dir/prepare.sh" "$@"
. "$example_dir/topology.sh"
. "$example_dir/host-platform.sh"
nico_local_select_host_platform
export NICO_LOCAL_OVS_CNI_IMAGE
NICO_LOCAL_OVS_CNI_IMAGE=$(timeout --kill-after=5s 30s "${VM_BIN:-vm}" shell nico-local-dpf-nico -- \
  cat /usr/share/nico-local/ovs-cni/cni-cluster.ref)
nico_watch_onboarding &
observer=$!
stop_observer() {
  status=$?
  trap - EXIT
  if kill -0 "$observer" 2>/dev/null; then
    kill "$observer" || echo 'warning: could not stop onboarding observer' >&2
  fi
  wait "$observer" || echo 'warning: onboarding observer exited unsuccessfully' >&2
  exit "$status"
}
trap stop_observer EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
nico_timed_stage enrollment "$example_dir/enroll.sh"
nico_timed_stage dpu-provisioning "$example_dir/provision-dpf.sh"
nico_timed_stage dpf-services-ready "$example_dir/verify-dpf.sh"
nico_timed_stage admin-service-gateway python3 "$example_dir/configure-admin-gateway.py"
# Gate: hosts network-boot through these routes. Fail here, naming the missing
# route, rather than later as a host's PXE HTTP error.
nico_timed_stage admin-route-readiness python3 "$example_dir/verify-admin-routes.py"
nico_timed_stage tenant-allocation "$example_dir/configure-tenant.sh"
if [[ $NICO_LOCAL_NVLINK == true ]]; then
  nico_timed_stage nvlink-partition "$example_dir/verify-nvlink.sh"
fi
