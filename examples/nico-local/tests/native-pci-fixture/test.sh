#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail

test_dir=$(cd -- "$(dirname -- "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export FIXTURE_ROOT="$work"
mkdir -p "$work/bus/pci/devices" "$work/mlx5_core" "$work/virtio-pci" "$work/virtio_net"

# Redirect guest sysfs paths only in the mock. Never start a VM or run sudo.
mock_vm() {
  [[ "$*" == "shell nico-local-dpf-dpu-1 -- sudo sh -ceu "* ]] || return 2
  local command=$7
  shift 7
  cd "$FIXTURE_ROOT"
  sh -ceu '
    if [ "${REAL_FINDMNT:-0}" != 1 ]; then
      findmnt() { echo "${FSTYPE:-sysfs}"; }
    fi
    systemctl() { :; }
    devlink() {
      case "$*" in
        "dev eswitch show pci/0000:$SLOT."[01]) echo "mode switchdev" ;;
        "port show") printf "pci/0000:%s.0/1:\npci/0000:%s.1/2:\n" "$SLOT" "$SLOT" ;;
        *) exit 2 ;;
      esac
    }
  '"${command//\/sys\//./}" "$@"
}
export -f mock_vm
export VM_BIN=mock_vm

device() {
  local path=$work/bus/pci/devices/$1
  mkdir -p "$path"
  echo "${2:-0x15b3}" >"$path/vendor"
  echo "${3:-0xa2dc}" >"$path/device"
  ln -sfn "$work/${4:-mlx5_core}" "$path/driver"
}

check() {
  local expected=$1 status=0
  shift
  bash "$test_dir/../native-pci/live-test.sh" "$@" >"$work/log" 2>&1 || status=$?
  if [[ $expected == pass ]]; then
    [[ $status == 0 ]] && grep -Fxq NATIVE_DPU_PCI_PASSED "$work/log" && return 0
  elif [[ $status != 0 ]] && grep -Fq -- "$expected" "$work/log"; then
    return 0
  fi
  cat "$work/log" >&2
  echo "Expected '$expected', got exit $status" >&2
  exit 1
}

check_switchdev() {
  local port net=$work/class/net
  export SLOT=$1
  for port in 0 1; do
    mkdir -p "$net/p$port" "$net/p${port}virt/device"
    ln -sfn "$work/bus/pci/devices/0000:$SLOT.$port" "$net/p$port/device"
    ln -sfn "$work/virtio_net" "$net/p${port}virt/device/driver"
  done
  bash "$test_dir/../native-switchdev/live-test.sh" >"$work/log"
  grep -Fxq NATIVE_SWITCHDEV_NAMING_PASSED "$work/log"
}

bad_pair='Expected one 15b3:a2dc pair'
check "$bad_pair"
device 0000:01:00.0
check "$bad_pair"
device 0000:01:00.1
check pass
device 0000:03:00.0 0x1af4 0x1042 virtio-pci
check pass
device 0000:01:00.2
check "$bad_pair"
device 0000:01:00.2 0x1af4 0x1042 virtio-pci
for slot in 0000:04:00 0001:01:00; do
  device "$slot.0"
  device "$slot.1"
  check "$bad_pair"
  device "$slot.0" 0x1af4 0x1042 virtio-pci
  device "$slot.1" 0x1af4 0x1042 virtio-pci
done
check pass --expected-slot 01:00
check "Expected slot 03:00, found 01:00" --expected-slot 03:00
check "usage:" --expected-slot 02:00
check "usage:" --expected-slot
check_switchdev 01:00
device 0000:03:00.0
device 0000:03:00.1
check "$bad_pair" # Duplicate pairs.
device 0000:01:00.1 0x1af4 0x1042 virtio-pci
device 0000:03:00.0 0x1af4 0x1042 virtio-pci
check "$bad_pair" # Split pair.
device 0000:01:00.0 0x1af4 0x1042 virtio-pci
check "$bad_pair" # Lone function 1.
device 0000:03:00.0 0x15b3 0xffff
check "$bad_pair"
device 0000:03:00.0 0x1234
check "$bad_pair"
device 0000:03:00.0 0x15b3 0xa2dc virtio-pci
check "0000:03:00.0 is not bound to mlx5_core"
unlink "$work/bus/pci/devices/0000:03:00.0/driver"
check "0000:03:00.0 is not bound to mlx5_core"
device 0000:03:00.0
check pass
check pass --expected-slot 03:00
check_switchdev 03:00
FSTYPE=tmpfs check "./bus/pci/devices is not on sysfs"
# On Linux, also exercise the actual mount check against the temporary tree.
if command -v findmnt >/dev/null; then
  REAL_FINDMNT=1 check "./bus/pci/devices is not on sysfs"
  echo 'Verified rejection of the fixture filesystem with findmnt.'
fi
echo 'Native DPU PCI fixtures passed.'
