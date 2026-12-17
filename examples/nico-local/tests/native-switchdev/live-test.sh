#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
VM_BIN=${VM_BIN:-vm}
test_dir=$(cd -- "$(dirname -- "$0")" && pwd)
check_pair=$(<"$test_dir/../native-pci/check-pair.sh")
for guest in "${@:-nico-local-dpf-dpu-1}"; do
  # The guest shell expands the slot and port variables.
  # shellcheck disable=SC2016
  "$VM_BIN" shell "$guest" -- sudo sh -ceu "$check_pair"'
    systemctl is-enabled nico-local-native-network.service
    systemctl is-active nico-local-native-network.service
    require_sysfs /sys/bus/auxiliary/devices
    require_sysfs /sys/bus/auxiliary/drivers
    for port in 0 1; do
      pci=0000:$slot.$port
      test "$(basename "$(readlink -f /sys/class/net/p$port/device)")" = "$pci"
      test "$(basename "$(readlink -f /sys/class/net/p${port}virt/device/driver)")" = virtio_net
      require_sysfs "/sys/class/net/p$port"
      devlink dev eswitch show "pci/$pci" | grep -q "mode switchdev"
      devlink port show | grep -q "^pci/0000:$slot[.]$port/"
    done
    printf "NATIVE_SWITCHDEV_NAMING_PASSED\n"
  '
done
