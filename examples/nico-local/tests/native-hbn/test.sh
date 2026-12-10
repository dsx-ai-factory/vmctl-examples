#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
test_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
example_dir=$(cd -- "$test_dir/../.." && pwd)
fixture=$(mktemp -d /tmp/nico-native-hbn-test.XXXXXXXX)
trap 'rm -r -- "$fixture"' EXIT
NICO_LOCAL_HOST_COUNT=2
jq -n '{machines:[]}' | jq -e --argjson count 2 --argjson allow_empty true -f "$example_dir/dpu/build/native-stack.jq" >/dev/null
if jq -n '{machines:[]}' | jq -e --argjson count 2 --argjson allow_empty false -f "$example_dir/dpu/build/native-stack.jq" >/dev/null; then
  echo 'provisioning accepted an absent native stack' >&2; exit 1
fi
native_stack=$(jq -n '{machines:([
  range(1;3) | tostring as $n | {name:("nico-local-dpf-dpu-" + $n),nics:[
    {slot:1,native_device:"nic-client",network_name:("nico-local-dpf-uplink-" + $n)},
    {slot:2,native_device:"nic-fabric-b",network_name:("nico-local-dpf-uplink-" + $n + "b")}],
    devices:[{name:"nic-client",port:"dpu",descriptor:{ports:{dpu:{network:true}}}},
      {name:"nic-fabric-b",port:"dpu-b",descriptor:{ports:{"dpu-b":{network:true}}}}]}
] + [{name:"nico-local-dpf-tor",nics:([range(1;17) | tostring as $n | "", "b" |
  {network_name:("nico-local-dpf-uplink-" + $n + .)}] + [{network_name:"nico-local-dpf-fabric"}])}])}')
jq -e --argjson count 2 --argjson allow_empty false -f "$example_dir/dpu/build/native-stack.jq" <<< "$native_stack" >/dev/null
# A DPU can be stopped while DPF installs it; its retained topology must
# still participate in the preflight check.
printf '%s\n' "$native_stack" >"$fixture/machines.json"
cat >"$fixture/vm" <<'EOF'
#!/bin/sh
[ "$*" = 'ps --all --format json' ] || exit 1
cat "$NATIVE_STACK_FIXTURE"
EOF
chmod +x "$fixture/vm"
NATIVE_STACK_FIXTURE="$fixture/machines.json" VM_BIN="$fixture/vm" NICO_LOCAL_HOST_COUNT=2 \
  bash "$example_dir/check-native-stack.sh" false >/dev/null
if jq '.machines[0].nics[0].network_name="nico-local-dpf-fabric"' <<< "$native_stack" |
    jq -e --argjson count 2 --argjson allow_empty true -f "$example_dir/dpu/build/native-stack.jq" >/dev/null; then
  echo 'old shared-fabric stack passed native preflight' >&2; exit 1
fi
if jq '(.machines[] | select(.name == "nico-local-dpf-dpu-2").nics) |= map(select(.slot != 2))' <<< "$native_stack" |
    jq -e --argjson count 2 --argjson allow_empty false -f "$example_dir/dpu/build/native-stack.jq" >/dev/null; then
  echo 'missing second DPU uplink passed native preflight' >&2; exit 1
fi
echo 'Native stack preflight passed.'
