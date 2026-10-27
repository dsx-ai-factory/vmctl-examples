#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Runs a nico-admin-cli script in the lab's control plane from the host:
#
#   nico-admin.sh NAME SCRIPT [SECRETS]
#
# SCRIPT runs with the CLI as $cli; SECRETS is an optional KEY=VALUE file
# whose values reach the script as environment variables.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
VM_BIN=${VM_BIN:-vm}
machine=${NVLINK_SWITCH_NICO_VM:-nico}

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
  echo "usage: $0 NAME SCRIPT [SECRETS]" >&2
  exit 2
fi
name=$1
script=$2
secrets=${3:-}

guest_dir=/tmp/nvlink-admin-$name
"$VM_BIN" shell "$machine" -- rm -rf "$guest_dir"
"$VM_BIN" shell "$machine" -- mkdir -p "$guest_dir"
"$VM_BIN" cp "$example_dir/admin-cli-job.sh" "$machine:$guest_dir/admin-cli-job.sh"
"$VM_BIN" cp "$script" "$machine:$guest_dir/run.sh"
arguments=("$guest_dir/admin-cli-job.sh" "$name" "$guest_dir/run.sh")
if [ -n "$secrets" ]; then
  "$VM_BIN" cp "$secrets" "$machine:$guest_dir/secrets.env"
  arguments+=("$guest_dir/secrets.env")
fi
status=0
"$VM_BIN" shell "$machine" -- sudo bash "${arguments[@]}" || status=$?
"$VM_BIN" shell "$machine" -- rm -rf "$guest_dir"
exit "$status"
