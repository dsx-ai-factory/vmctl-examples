#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
profile=$(cd -- "$(dirname -- "$0")" && pwd)
example_dir=$(cd -- "$profile/.." && pwd)
source "$profile/../topology.sh"
VM_BIN=${VM_BIN:-vm}
# Publication writes these identities only after the OCI append succeeds.
expected=$(jq -er '.sha256 | select(test("^[0-9a-f]{64}$"))' "$example_dir/../rshim/stock-bfb.json")
published=$(timeout --kill-after=5s 30s "$VM_BIN" shell nico-local-dpf-nico -- \
  cat /usr/share/nico-local/install-images/dpu/{top-hash,layer-sha256})
if [[ $published != "sha256:$expected"$'\n'"$expected" ]]; then
  echo 'Published DPU image metadata does not match the pinned stock BFB' >&2
  exit 1
fi
for number in $host_numbers; do
  timeout --kill-after=5s 30s "$VM_BIN" shell "nico-local-dpf-dpu-$number" -- sudo bash -se <<'GUEST'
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
