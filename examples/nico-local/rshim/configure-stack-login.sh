#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail

vm=${VM_BIN:-vm}
profile=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(cd -- "$profile/../../.." && pwd)
control=nico-local-dpf-nico
namespace=${NICO_LOCAL_DPF_NAMESPACE:-dpf-operator-system}
(( $# > 0 )) || { echo 'expected DPU host numbers' >&2; exit 2; }
work=$(mktemp -d)
guest_spec=
cleanup() {
  if [[ -n $guest_spec ]]; then
    "$vm" shell "$control" -- rm -f -- "$guest_spec" || echo 'could not remove temporary flavor' >&2
  fi
  rm -rf -- "$work"
}
trap cleanup EXIT

for number in "$@"; do
  # All DPUs using the same DPF flavor must authorize the same stack key.
  "$vm" inspect "nico-local-dpf-dpu-$number" |
    jq -er '.env.VM_SSH_AUTHORIZED_KEY | strings | split(" ") | .[:2] | join(" ")' >"$work/target.pub"
  if [[ -f $work/stack.pub ]]; then
    cmp -s "$work/stack.pub" "$work/target.pub" || {
      echo "DPU $number has a different management key from its peers" >&2; exit 1;
    }
  else
    cp "$work/target.pub" "$work/stack.pub"
  fi
done

python3 "$profile/prepare-flavor.py" >"$work/spec.json"
python3 "$profile/authorize-flavor.py" "$work/spec.json" "$work/stack.pub" "$profile/vsock-ssh.py"
guest_spec=$("$vm" shell "$control" -- mktemp /tmp/nico-stack-flavor.XXXXXXXX)
"$vm" cp "$work/spec.json" "$control:$guest_spec"
# At this pre-enrollment point the same hardware/owner checks that protect
# image construction also protect replacement of the immutable DPF flavors.
"$vm" shell "$control" -- sudo env NICO_LOCAL_NATIVE_DOCA_SPEC="$guest_spec" \
  NICO_LOCAL_DPF_NAMESPACE="$namespace" bash -s -- --image-build \
  <"$repo/library/nico/lab/build/configure-static-dpf.sh"
"$vm" shell "$control" -- sudo kubectl -n "$namespace" get dpuflavors -o json |
  jq -e --slurpfile expected "$work/spec.json" '
    [.items[] | select(.spec.dpuMode == "zero-trust" and
      any(.spec.nvconfig[]?.parameters[]?; . == "HIDE_PORT2_PF=True"))] |
    length > 0 and all(.[]; .spec.bfcfgParameters == $expected[0].bfcfgParameters)
  ' >/dev/null
printf 'Stock BFB flavor verified for stack key %s\n' "$(ssh-keygen -lf "$work/stack.pub" | cut -d' ' -f2)"
