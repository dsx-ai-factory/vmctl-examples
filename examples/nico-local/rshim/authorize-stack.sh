#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
vm_bin=${VM_BIN:-vm}
stack=nico-local-dpf
(( $# > 0 )) || { echo 'Expected DPU numbers' >&2; exit 2; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

"$vm_bin" stack identity --public "$stack" >"$work/stack.pub"
ssh-keygen -lf "$work/stack.pub" >/dev/null
key=$(awk 'NR == 1 {print $1, $2}' "$work/stack.pub")
for number in "$@"; do
  [[ $number =~ ^[1-7]$ ]] || exit 2
  machine=$stack-dpu-$number
  "$vm_bin" inspect "$machine" | jq -e --arg stack "$stack" --arg key "$key" '
    .stack == $stack and
    (.env.VM_SSH_AUTHORIZED_KEY | split(" ") | .[:2] | join(" ")) == $key
  ' >/dev/null || { echo "Unexpected stack identity for $machine" >&2; exit 1; }
done

python3 "$here/prepare-flavor.py" >"$work/spec.json"
python3 "$here/authorize-flavor.py" "$work/spec.json" "$work/stack.pub" "$here/vsock-ssh.py"
cp "$here/../../../library/nico/lab/build/configure-static-dpf.sh" "$work/"
# Use the library's guarded pre-enrollment replacement path. It checks for
# hardware again after quiescing NICo and restores the API on failure.
tar -C "$work" -cf - spec.json configure-static-dpf.sh |
  "$vm_bin" shell "$stack-nico" -- sudo bash -euc '
    dir=$(mktemp -d)
    trap "rm -rf -- $dir" EXIT
    tar -C "$dir" -xf -
    NICO_LOCAL_NATIVE_DOCA_SPEC="$dir/spec.json" bash "$dir/configure-static-dpf.sh" --image-build
  '

"$vm_bin" shell "$stack-nico" -- sudo /snap/bin/microk8s kubectl get dpuflavors \
  -n dpf-operator-system -o json |
  jq -e --slurpfile expected "$work/spec.json" '
    [.items[].spec | select(.dpuMode == "zero-trust" and
      any(.nvconfig[]?.parameters[]?; . == "HIDE_PORT2_PF=True"))] |
    length > 0 and all(.[]; .bfcfgParameters == $expected[0].bfcfgParameters)
  ' >/dev/null || { echo 'DPF flavors did not retain the stack SSH configuration' >&2; exit 1; }
echo 'Verified stack SSH configuration in NICo DPU flavors'
