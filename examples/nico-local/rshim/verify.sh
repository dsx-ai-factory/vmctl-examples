#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
profile=$(cd -- "$(dirname -- "$0")" && pwd)
example_dir=$(cd -- "$profile/.." && pwd)
source "$profile/../topology.sh"
VM_BIN=${VM_BIN:-vm}
for number in $host_numbers; do
  "$VM_BIN" shell "nico-local-dpf-dpu-$number" -- sudo bash -se <<'GUEST'
set -euo pipefail
source /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 ]]
[[ $(getconf PAGESIZE) == 65536 ]]
[[ $(findmnt -n -o SOURCE /) == /dev/vda* ]]
systemctl is-active --quiet serial-getty@ttyAMA0.service
systemctl is-active --quiet vm-vsock-ssh.service
printf 'Vendor OS: %s; kernel: %s; boot: %s\n' "$PRETTY_NAME" "$(uname -r)" "$(cat /proc/sys/kernel/random/boot_id)"
GUEST
done
