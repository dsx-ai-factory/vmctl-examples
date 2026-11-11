#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -eu
. /etc/vm/environment
# Public disposable lab credential, matching seed-credentials.sh. Never read account state.
export NICO_LOCAL_BMC_UPSTREAM_PASSWORD=${NICO_LOCAL_BMC_UPSTREAM_PASSWORD:-nico-local-rotated}
if [ "${NICO_LOCAL_BFB_MODE:-}" = stock-rshim ]; then
  export NICO_LOCAL_BFB_MODE
fi
. /usr/local/libexec/vm-interface-discovery
case "$(uname -m)" in
  x86_64|amd64) slot=01:00.0 ;;
  aarch64|arm64) slot=00:03.0 ;;
  *) echo 'unsupported BMC architecture' >&2; exit 1 ;;
esac
interface=$(interface_for_pci_slot "$slot")
state=/var/lib/nico-local/bmc
install -d -m 0700 "$state"
if [ ! -s "$state/redfish.crt" ] || [ ! -s "$state/redfish.key" ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -subj /CN=nico-local-bmc -addext "subjectAltName=DNS:nico-local-bmc,IP:127.0.0.1" \
    -keyout "$state/redfish.key" -out "$state/redfish.crt"
  chmod 0600 "$state/redfish.key"
fi
exec /usr/local/libexec/nico-local-bmc-proxy "$BMC_INSTANCE_INDEX" "$interface" "$state/redfish.crt" "$state/redfish.key"
