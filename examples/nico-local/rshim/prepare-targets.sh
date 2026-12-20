#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
VM_BIN=${VM_BIN:-vm}
[[ $# -gt 0 ]] || { echo 'usage: prepare-targets.sh HOST_NUMBER...' >&2; exit 2; }
for number in "$@"; do
  [[ $number =~ ^[1-7]$ ]] || { echo 'host number must be 1 through 7' >&2; exit 2; }
done
for number in "$@"; do
  host=nico-local-dpf-host-$number
  dpu=nico-local-dpf-dpu-$number
  # A host firmware reset can ask board_power to start its DPU again. Closing
  # that host runtime joins the power worker before we stop and edit the DPU.
  # Both disks are still unprovisioned here; enrollment has not started.
  "$VM_BIN" kill "$host"
  "$VM_BIN" kill "$dpu"
  "$VM_BIN" machine detach-config-drive "$dpu"
  if [[ ${NICO_LOCAL_HARDWARE:-bf3} == mixed && $number == 1 ]]; then
    VM_BIN="$VM_BIN" python3 "$(dirname "$0")/bf4_firmware.py"
  fi
  "$VM_BIN" start "$dpu"
  "$VM_BIN" start "$host"
done
