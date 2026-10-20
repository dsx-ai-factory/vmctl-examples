#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
example_dir=$(cd -- "$(dirname -- "$0")/../.." && pwd)
PREPARER=$example_dir/prepare.sh
stack_up_line=$(grep -Fn '"$VM_BIN" stack up -f "$stack_file"' \
  "$PREPARER" | cut -d: -f1)
site_root_publish_line=$(grep -Fn \
  '/usr/share/nico-local/publish-site-root.sh --pxe-only' \
  "$PREPARER" | cut -d: -f1)
[[ -n "$stack_up_line" && -n "$site_root_publish_line" &&
  "$site_root_publish_line" -gt "$stack_up_line" ]] || {
  printf 'NICo-local preparation does not republish the site root after the final PXE rollout.\n' >&2
  exit 1
}

grep -Fq native-v1 "$example_dir/dpu/build/Image.pkr.hcl"
