#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail

test_dir=$(cd -- "$(dirname -- "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export PCI_ROOT="$work/devices"
mkdir -p "$PCI_ROOT" "$work/mlx5_core" "$work/virtio-pci"

# Run the live guest command against a temporary PCI tree without starting a VM.
mock_vm() {
  [[ "$*" == "shell nico-local-dpf-dpu-1 -- sudo sh -ceu "* ]] || return 2
  local sysfs=/sys/bus/pci/devices
  cd "$PCI_ROOT"
  sh -ceu 'findmnt() { echo "${FSTYPE:-sysfs}"; }; '"${7//$sysfs/.}"
}
export -f mock_vm
export VM_BIN=mock_vm

device() {
  local path=$PCI_ROOT/0000:$1
  mkdir -p "$path"
  echo "${2:-0x15b3}" >"$path/vendor"
  echo "${3:-0xa2dc}" >"$path/device"
  ln -sfn "$work/${4:-mlx5_core}" "$path/driver"
}

check() {
  local expected=$1 actual=fail
  if bash "$test_dir/../native-pci/live-test.sh" >"$work/log" 2>&1; then
    grep -Fxq NATIVE_DPU_PCI_PASSED "$work/log"
    actual=pass
  fi
  if [[ $actual != "$expected" ]]; then
    cat "$work/log" >&2
    echo "$2: expected $expected, got $actual" >&2
    exit 1
  fi
}

check fail "no devices"
device 01:00.0
device 01:00.1
check pass "MST pair"
device 03:00.0 0x1af4 0x1042 virtio-pci
check pass "MST pair with virtio disk"
device 03:00.0
device 03:00.1
check fail "duplicate pairs"
device 01:00.1 0x1af4 0x1042 virtio-pci
device 03:00.0 0x1af4 0x1042 virtio-pci
check fail "split pair"
device 01:00.0 0x1af4 0x1042 virtio-pci
check fail "missing function"
device 03:00.0 0x15b3 0xffff
check fail "wrong device"
device 03:00.0 0x1234
check fail "wrong vendor"
device 03:00.0 0x15b3 0xa2dc virtio-pci
check fail "wrong driver"
device 03:00.0
check pass "NICo pair"
FSTYPE=tmpfs check fail "non-sysfs mount"
echo 'Native DPU PCI fixtures passed.'
