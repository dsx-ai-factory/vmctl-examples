#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
example=$(cd -- "$(dirname -- "$0")/../.." && pwd)
python3 "$example/rshim/profile-test.py"
python3 "$example/rshim/prepare-targets-test.py"
python3 "$example/rshim/bf4-firmware-test.py"
python3 "$example/bf4-reconcile-test.py"
python3 "$example/../rshim/stock-bfb-test.py"
python3 "$example/../rshim/cloud-config-test.py"
python3 "$example/../rshim/prepare-root-test.py"
python3 "$example/../rshim/stage-daemon-test.py"

# Exercise deployment with two different stack identities and a stale flavor.
fixture=$(mktemp -d)
trap 'rm -rf "$fixture"' EXIT
export fixture VM_BIN="$fixture/vm"
python3 - "$fixture" <<'PY'
from pathlib import Path
import base64, sys
for i in (1, 2):
    blob = b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([i]) * 32
    (Path(sys.argv[1]) / f'{i}.pub').write_text('ssh-ed25519 ' + base64.b64encode(blob).decode())
PY
cat >"$VM_BIN" <<'VM'
#!/usr/bin/env bash
set -eu
case "$1 $2" in
  "stack identity")
    [[ $3 == --public && $4 == nico-local-dpf ]]
    cat "$fixture/$identity.pub" ;;
  "inspect nico-local-dpf-dpu-"*)
    jq -n --arg key "$(cat "$fixture/${inspect_key:-$identity}.pub")" \
      '{stack:"nico-local-dpf",env:{VM_SSH_AUTHORIZED_KEY:$key}}' ;;
  "shell nico-local-dpf-nico")
    if [[ $5 == bash ]]; then
      tar -C "$fixture" -xf -
      [[ -s $fixture/configure-static-dpf.sh ]]
      if [[ ! -v stale ]]; then cp "$fixture/spec.json" "$fixture/live"; fi
    else
      jq '{items:[{spec:.}]}' "$fixture/live"
    fi ;;
  *) exit 3 ;;
esac
VM
chmod +x "$VM_BIN"
helper=$example/rshim/authorize-stack.sh
export identity=1
if inspect_key=2 bash "$helper" 1 2; then exit 1; fi
[[ ! -e $fixture/live ]]
bash "$helper" 1 2
export identity=2
if stale=1 bash "$helper" 1 2; then exit 1; fi
bash "$helper" 1 2
encoded=$(printf '%s\n' "$(cat "$fixture/2.pub")" | base64 -w0)
grep -Fq "$encoded" "$fixture/live"
