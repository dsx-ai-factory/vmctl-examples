#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
profile=$(cd -- "$(dirname -- "$0")" && pwd)
example_dir=$(cd -- "$profile/.." && pwd)
source "$profile/../topology.sh"
VM_BIN=${VM_BIN:-vm}
for number in $host_numbers; do
  "$VM_BIN" shell "nico-local-dpf-dpu-bmc-$number" -- sudo python3 - <<'PY'
import hashlib, json, pathlib
root = pathlib.Path('/var/lib/nico-local/rshim')
jobs = list(root.glob('*/installation.json'))
assert len(jobs) == 1, f'expected one BMC installation journal; found {len(jobs)}'
job = json.loads(jobs[0].read_text())
assert job['phase'] == 'booted', job
pin = json.loads(pathlib.Path('/usr/share/nico-local/rshim/stock-bfb.json').read_text())
with (jobs[0].parent / 'stock.bfb').open('rb') as stream:
    actual = hashlib.file_digest(stream, 'sha256').hexdigest()
assert actual == pin['sha256'], (actual, pin['sha256'])
assert pathlib.Path('/dev/rshim0/console').is_char_device()
print(f'Installed unchanged vendor BFB: {actual}')
PY
  bmc="nico-local-dpf-dpu-bmc-$number"
  "$VM_BIN" cp "$profile/../../dpf/rshim/serial-boot-id.py" "$bmc:/tmp/nico-rshim-serial-boot-id.py"
  console_boot_id=$("$VM_BIN" shell "$bmc" -- sudo python3 /tmp/nico-rshim-serial-boot-id.py --wait-cloud-init)
  "$VM_BIN" shell "nico-local-dpf-dpu-$number" -- sudo bash -se -- "$console_boot_id" <<'GUEST'
set -euo pipefail
source /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 ]]
[[ $(getconf PAGESIZE) == 65536 ]]
[[ $(findmnt -n -o SOURCE /) == /dev/vda* ]]
systemctl is-active --quiet serial-getty@ttyAMA0.service
systemctl is-active --quiet vm-vsock-ssh.service
[[ $(cat /proc/sys/kernel/random/boot_id) == "$1" ]]
printf 'Vendor OS: %s; kernel: %s; boot: %s\n' "$PRETTY_NAME" "$(uname -r)" "$(cat /proc/sys/kernel/random/boot_id)"
GUEST
done
