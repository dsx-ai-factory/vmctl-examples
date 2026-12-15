#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -eu
. /etc/vm/environment
state=/var/lib/nico-local/bmc
install -d -m 0700 "$state"
if [ ! -s "$state/redfish.crt" ] || [ ! -s "$state/redfish.key" ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -subj /CN=nico-local-bmc -addext "subjectAltName=DNS:nico-local-bmc,IP:127.0.0.1" \
    -keyout "$state/redfish.key" -out "$state/redfish.crt"
  chmod 0600 "$state/redfish.key"
fi
exec /usr/local/libexec/nico-local-bmc-proxy "$BMC_INSTANCE_INDEX" "$state/redfish.crt" "$state/redfish.key"
