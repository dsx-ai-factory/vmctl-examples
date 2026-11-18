#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
# Run inside the enrolled ASTRA controller, including from the viz terminal.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
export NICO_LOCAL_KEYCLOAK_ORIGIN=http://127.0.0.1:30082
export NICO_LOCAL_REST_API=http://127.0.0.1:30083/v2/org/ncx/nico
export NICO_REST_TOKEN_FILE=- NICO_REST_TOKEN_COMMAND="$here/get-token.sh"
export NICO_LOCAL_MACHINE_PREFIX=nico-local-dpf
export NICO_LOCAL_VPC_WAIT_SECONDS=1800
export NICO_LOCAL_VERIFY_UNALLOCATED_HOST=false
export NICO_LOCAL_OPERATING_SYSTEM_NAME=nico-local-ubuntu
export NICO_LOCAL_VPC_NAME=nico-local-dpf-two-hosts
export NICO_LOCAL_VPC_PREFIX_NAME=nico-local-dpf-host-network
export NICO_LOCAL_SITE_IP_BLOCK_NAME=nico-local-dpf-site-network
export NICO_LOCAL_ALLOCATION_NAME=nico-local-dpf-network-allocation
export NICO_LOCAL_NVLINK_LOGICAL_PARTITION_NAME=nico-local-dpf-nvlink
export NICO_LOCAL_SPECTRUM_X_PARTITION_NAME=${NICO_LOCAL_SPECTRUM_X_PARTITION_NAME:-viz-svpc-demo-a}
export NICO_LOCAL_SPECTRUM_X_DEVICE='NVIDIA Dual ConnectX-9 SuperNIC C9280V for Vera Rubin NVL 144 systems, Crypto Enabled, Secure Boot Enabled, Liquid Cooled'
export NICO_LOCAL_SPECTRUM_X_COUNT=8
python3 "$here/viz-demo.py" create --guest --evidence /tmp/viz-svpc-demo
# Cold Scout boots can outlast the lab token. Re-enter the existing idempotent
# named-resource workflow with a fresh session only after a definitive 401.
session_log=$(mktemp "${TMPDIR:-/tmp}/vmctl-nico-tenant.XXXXXX")
trap 'rm -f "$session_log"' EXIT
for attempt in 1 2 3; do
  status=0
  bash "$here/get-token.sh" | sh "$here/configure-vpc.sh" 2>&1 | tee "$session_log" || status=$?
  if [[ $status == 0 ]]; then
    exit 0
  fi
  if [[ $attempt -lt 3 ]] && grep -Eq '^curl: [(]22[)] .*error: 401$' "$session_log"; then
    printf 'Lab session expired; renewing and resuming named resources (attempt %s of 3)\n' "$((attempt + 1))"
  else
    exit "$status"
  fi
done
