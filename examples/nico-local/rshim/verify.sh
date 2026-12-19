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
  if [[ $NICO_LOCAL_HARDWARE == mixed && $number == 1 ]]; then
    "$VM_BIN" shell nico-local-dpf-dpu-bmc-1 -- sudo python3 - <<'MEDIA'
import json, pathlib, re
for slot in ('IMAGE', 'CONFIG'):
    path = pathlib.Path('/var/lib/nico-local/bmc/bf4-media') / (slot + '.json')
    record = json.loads(path.read_text())
    receipt = record['Receipt']
    assert record['Slot'] == slot and not record['Failure']
    assert receipt['id'] and receipt['size_bytes'] > 0
    assert re.fullmatch('[a-f0-9]{64}', receipt['sha256'])
    print(slot, receipt['sha256'])
MEDIA
  else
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
  fi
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
