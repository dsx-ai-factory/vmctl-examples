#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT

# Both live checks prepend this code to their guest command.
require_sysfs() {
  if [ "$(findmnt -n -T "$1" -o FSTYPE)" != sysfs ]; then
    echo "$1 is not on sysfs" >&2
    exit 1
  fi
}

require_sysfs /sys/bus/pci/devices
expected=${1:-auto}
set --
# Count every matching function before checking the layout. Unrelated devices
# such as the MST guest's virtio disk can occupy the other slot.
for path in /sys/bus/pci/devices/*; do
  [ -d "$path" ] || continue
  read -r vendor < "$path/vendor"
  [ "$vendor" = 0x15b3 ] || continue
  read -r device < "$path/device"
  [ "$device" = 0xa2dc ] || continue
  set -- "$@" "${path##*/}"
done
case "$*" in
  "0000:01:00.0 0000:01:00.1") slot=01:00 ;;
  "0000:03:00.0 0000:03:00.1") slot=03:00 ;;
  *)
    echo "Expected one 15b3:a2dc pair at 01:00 or 03:00, found: $*" >&2
    exit 1 ;;
esac
if [ "$expected" != auto ] && [ "$slot" != "$expected" ]; then
  echo "Expected slot $expected, found $slot" >&2
  exit 1
fi
for pci do
  driver=/sys/bus/pci/devices/$pci/driver
  if [ ! -L "$driver" ] || [ ! -d "$driver" ] ||
     [ "$(basename "$(readlink -f "$driver")")" != mlx5_core ]; then
    echo "$pci is not bound to mlx5_core" >&2
    exit 1
  fi
done
