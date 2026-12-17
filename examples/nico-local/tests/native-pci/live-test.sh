#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
VM_BIN=${VM_BIN:-vm}
for guest in "${@:-nico-local-dpf-dpu-1}"; do
  "$VM_BIN" shell "$guest" -- sudo sh -ceu '
    test "$(findmnt -n -T /sys/bus/pci/devices -o FSTYPE)" = sysfs
    # The MST fixture places the pair at 01:00, while NICo uses 03:00.
    # A different device (such as a virtio disk) can occupy the other slot.
    set --
    for path in /sys/bus/pci/devices/0000:0[13]:00.[01]; do
      test -d "$path" || continue
      test "$(cat "$path/vendor")" = 0x15b3 || continue
      test "$(cat "$path/device")" = 0xa2dc || continue
      if test "$(basename "$(readlink -f "$path/driver")")" != mlx5_core; then
        echo "$path is not bound to mlx5_core" >&2
        exit 1
      fi
      set -- "$@" "${path##*/}"
    done
    case "$*" in
      "0000:01:00.0 0000:01:00.1"|"0000:03:00.0 0000:03:00.1") ;;
      *)
        echo "Expected one 15b3:a2dc pair at 01:00 or 03:00, found: $*" >&2
        exit 1 ;;
    esac
    printf "NATIVE_DPU_PCI_PASSED\n"
  '
done
