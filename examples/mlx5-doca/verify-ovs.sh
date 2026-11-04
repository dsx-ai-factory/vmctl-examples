#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Verify an existing lab. This does not create or remove VMs.
set -euo pipefail
restore() { vm shell mlx5-doca-dpu -- sudo mlx5-ovs forward; }
ping_all() {
    local machine=$1 address=$2 count=$3
    vm shell "$machine" -- sh -c 'export LC_ALL=C; output=$(ping -n -c "$2" -i 0.2 -W 2 "$1") || { printf "%s\n" "$output"; exit 1; }; printf "%s\n" "$output"; printf "%s\n" "$output" | grep -q ", 0% packet loss"' sh "$address" "$count"
}
trap restore EXIT
vm shell mlx5-doca-dpu -- sudo mlx5-ovs prepare
ping_all mlx5-doca-host 198.18.0.2 20
ping_all mlx5-doca-peer 198.18.0.1 20
# The vendor polls flow counters asynchronously.
check_offload() {
    for attempt in {1..15}; do
        if vm shell mlx5-doca-dpu -- sudo mlx5-ovs check-offload "$@"; then return 0; fi
        if (( attempt == 15 )); then return 1; fi
        sleep 1
    done
}
check_offload --min-packets 5
check_offload --source 198.18.0.2 --destination 198.18.0.1 --output hostpf --min-packets 5
vm shell mlx5-doca-dpu -- sudo mlx5-ovs drop
sleep 2
# Preserve the guest ping exit status. Exit 1 means packet loss; 2 is an error.
vm shell mlx5-doca-host -- sh -c 'set +e; ping -n -c 6 -i 0.2 -W 1 198.18.0.2; result=$?; test "$result" = 1'
check_offload --output drop --min-packets 2
printf '%s\n' DCA_DROP_PASSED
vm shell mlx5-doca-dpu -- sudo mlx5-ovs forward
ping_all mlx5-doca-host 198.18.0.2 5
printf '%s\n' DCA_RECOVERY_PASSED
vm shell mlx5-doca-dpu -- sudo mlx5-ovs status
trap - EXIT
printf '%s\n' MLX5_DOCA_OVS_PASSED
