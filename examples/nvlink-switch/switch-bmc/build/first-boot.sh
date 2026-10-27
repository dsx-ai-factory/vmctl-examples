#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Gives the switch tray's BMC its static address on the switch management
# network, then runs the library BMC's own first-boot hook:
#
#   BMC_MGMT_MAC      MAC of the BMC's management NIC
#   BMC_MGMT_ADDRESS  its address in CIDR form, inside NICo's underlay segment
set -eu
. /etc/vm/environment
: "${BMC_MGMT_MAC:?BMC_MGMT_MAC is required}"
: "${BMC_MGMT_ADDRESS:?BMC_MGMT_ADDRESS is required}"
# netplan configuration must be private, but the networkd files that netplan
# generates from it must stay readable to systemd-networkd.
(
umask 077
printf 'network:\n  version: 2\n  ethernets:\n    mgmt:\n      match:\n        macaddress: "%s"\n      dhcp4: false\n      addresses: ["%s"]\n' \
  "$BMC_MGMT_MAC" "$BMC_MGMT_ADDRESS" >/etc/netplan/60-switch-bmc-management.yaml
)
rm -f /etc/netplan/50-vm-library.yaml
netplan apply
exec /usr/local/libexec/vm-library-bmc-first-boot
