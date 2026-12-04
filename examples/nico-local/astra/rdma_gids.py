# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Discover IPv4 RoCEv2 identities without assuming GID table ordering."""
import ipaddress
import json
from pathlib import Path


def discover_gids(sysfs=Path('/sys')):
    mapping = {}
    for device in (sysfs / 'class/infiniband').iterdir():
        port = device / 'ports/1'
        for gid in (port / 'gids').glob('*'):
            try:
                kind = (port / 'gid_attrs/types' / gid.name).read_text().strip()
                interface = (port / 'gid_attrs/ndevs' / gid.name).read_text().strip()
                address = ipaddress.IPv6Address(gid.read_text().strip()).ipv4_mapped
                mac = (sysfs / 'class/net' / interface / 'address').read_text().strip().lower()
            except (OSError, ValueError):
                continue
            if kind == 'RoCE v2' and address is not None:
                mapping.setdefault(mac, []).append(dict(device=device.name,
                    interface=interface, gid_index=int(gid.name), address=str(address)))
    return mapping


def select_gid(mapping, mac, address):
    matches = [g for g in mapping.get(mac.lower(), []) if g['address'] == address]
    if len(matches) != 1:
        raise ValueError(f'{mac} at {address}: expected one IPv4 RoCEv2 GID, found {matches}')
    return matches[0]
