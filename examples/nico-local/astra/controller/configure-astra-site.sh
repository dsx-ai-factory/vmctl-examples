#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
# Existing first-boot hook: runs after the topology writer, before API start.
set -euo pipefail
# Keepalived needs a primary IPv4 address before NICo waits for DPF cleanup.
# This is the same persistent drop-in used by configure-service-uplink.py.
install -d -m 0755 /etc/systemd/network/05-vm-nico-oob.network.d
printf '[Network]\nAddress=192.168.50.250/24\n' > /etc/systemd/network/05-vm-nico-oob.network.d/50-nico-provisioning.conf
chmod 0644 /etc/systemd/network/05-vm-nico-oob.network.d/50-nico-provisioning.conf
networkctl reload
networkctl reconfigure nico-vm-oob
bash /usr/share/nico-local/hbn/configure-site.sh
python3 /usr/share/nico-astra/configure.py --before-api-start
