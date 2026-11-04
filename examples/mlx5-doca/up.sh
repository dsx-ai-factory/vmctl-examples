#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
cleanup_on_failure() {
    local status=$?
    trap - EXIT
    if (( status != 0 )); then
        vm stack down --force -f "$here/vm.yaml"
    fi
    exit "$status"
}
trap cleanup_on_failure EXIT
vm stack up -f "$here/vm.yaml"
for role in host peer; do
    vm cp "$here/endpoint.py" "mlx5-doca-$role:/tmp/dca-endpoint.py"
    vm shell "mlx5-doca-$role" -- sudo python3 /tmp/dca-endpoint.py "$role"
done
vm shell mlx5-doca-dpu -- sudo mlx5-flow-prepare
trap - EXIT
