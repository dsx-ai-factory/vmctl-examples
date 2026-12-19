#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
if [[ ! -e /dev/mst/mt41695_pciconf0 ]]; then mst start; fi
for pf in 0 1; do
  device=pci/0000:03:00.$pf
  if devlink dev eswitch show "$device" | grep -q 'mode legacy'; then
    devlink dev param set "$device" name flow_steering_mode value dmfs cmode runtime
    devlink dev eswitch set "$device" mode switchdev
  fi
  devlink dev eswitch show "$device" | grep -q 'mode switchdev'
done
# The installer creates these default bridges before DPF owns the uplinks.
ovs-vsctl --timeout=15 --no-wait --if-exists del-br ovsbr1 -- --if-exists del-br ovsbr2
