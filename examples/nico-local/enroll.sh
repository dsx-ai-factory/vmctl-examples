#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT

set -euo pipefail

[[ "$#" -eq 0 ]] || {
  echo "usage: $0" >&2
  exit 2
}

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
. "$example_dir/topology.sh"
repo_root=$(cd -- "$example_dir/../.." && pwd)
VM_BIN=${VM_BIN:-$(command -v vm || true)}
[[ -x "$VM_BIN" ]] || {
  echo "installed vm is unavailable in PATH" >&2
  exit 1
}


if [[ $NICO_LOCAL_HARDWARE == mixed ]]; then
  VM_BIN="$VM_BIN" python3 "$example_dir/configure-bf4.py"
fi

VM_BIN="$VM_BIN" "$example_dir/get-token.sh" |
  NICO_REST_TOKEN_FILE=- \
  NICO_REST_URL=http://127.0.0.1:$((18388 + NICO_LOCAL_PORT_OFFSET))/v2/org/ncx/nico \
  NICO_LOCAL_EXPECTED_MACHINE_DPF=true \
  NICO_LOCAL_EXPECTED_MACHINE_COUNT="$NICO_LOCAL_HOST_COUNT" \
  NICO_LOCAL_EXPECTED_MACHINE_PREFIX=nico-local-dpf \
    "$repo_root/library/nico/lab/build/configure-example.sh"

echo "registered $NICO_LOCAL_HOST_COUNT previously unenrolled DPF-capable systems through the NICo REST API"
