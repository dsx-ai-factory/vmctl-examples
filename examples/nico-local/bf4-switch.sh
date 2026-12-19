#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
# ISO provisioning skips the bf.cfg hook. AppArmor is already running when
# cloud-init installs this script, so load the HBN rules before DPF starts.
if [[ -r /sys/module/apparmor/parameters/enabled ]] && grep -q '^Y' /sys/module/apparmor/parameters/enabled; then
  /usr/local/libexec/nico-local-configure-hbn-apparmor
  for profile in usr.sbin.rsyslogd bgpd staticd bfdd; do
    path=/etc/apparmor.d/$profile
    if [[ -f $path && ! -e /etc/apparmor.d/disable/$profile ]]; then
      apparmor_parser -r -K "$path"
    fi
  done
fi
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
