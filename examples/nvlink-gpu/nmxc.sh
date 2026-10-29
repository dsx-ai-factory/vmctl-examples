#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Drives the switch tray's NMX controller, as a fabric manager would:
#
#   nmxc.sh enable              enable the cluster and start the NMX-C app
#   nmxc.sh list|create|delete  manage partitions (the switch's nmxc tool)
set -euo pipefail

VM_BIN=${VM_BIN:-vm}

if [[ ${1:-} != enable ]]; then
  exec "$VM_BIN" shell nvswitch -- sudo nmxc "$@"
fi

"$VM_BIN" shell nvswitch -- sudo -u admin sh -ceu 'nv set cluster state enabled && nv config apply -y' >/dev/null
"$VM_BIN" shell nvswitch -- curl --fail --silent --show-error --insecure --user admin:admin \
  --request POST --header 'content-type: application/json' \
  --data '{"@update":{"state":"start","parameters":{"state":"enabled"}}}' \
  https://127.0.0.1/nvue_v1/cluster/apps/nmx-controller/manager >/dev/null
for _ in $(seq 60); do
  if "$VM_BIN" shell nvswitch -- sudo nmxc list >/dev/null 2>&1; then
    echo 'NMX controller running'
    exit 0
  fi
  sleep 1
done
echo 'the switch NMX controller did not start within 60s' >&2
exit 1
