#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
namespace=${1:?namespace required}
flavor=${2:?BF4 flavor required}
[[ $namespace =~ ^[a-z0-9-]+$ && $flavor =~ ^nico-local-bf4-[0-9a-f]{12}$ ]]
vm_bin=${VM_BIN:-vm}
guest=nico-local-dpf-nico
tmp=$("$vm_bin" shell "$guest" -- mktemp)
"$vm_bin" cp "$(dirname "$0")/bf4_reconcile.py" "$guest:$tmp"
"$vm_bin" shell "$guest" -- sudo bash -ec '
install -m 0755 "$1" /usr/local/libexec/nico-local-bf4-reconcile
rm -f -- "$1"
cat >/etc/systemd/system/nico-local-bf4.service <<UNIT
[Unit]
Description=Reconcile NICo local BF4 deployment after API startup
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /usr/local/libexec/nico-local-bf4-reconcile $2 $3
UNIT
cat >/etc/systemd/system/nico-local-bf4.timer <<UNIT
[Unit]
Description=Check mixed BF4 deployment settings
[Timer]
OnBootSec=30s
OnUnitInactiveSec=30s
AccuracySec=5s
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now nico-local-bf4.timer
systemctl start nico-local-bf4.service
' -- "$tmp" "$namespace" "$flavor"
