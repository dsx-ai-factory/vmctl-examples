#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Guest-side discovery and management setup using stock Linux interfaces."""
import argparse
import ipaddress
import json
from pathlib import Path
import subprocess


def discover():
    devices = []
    for path in sorted(Path('/sys/class/infiniband').glob('*')):
        port = path / 'ports/1'
        if (port / 'link_layer').read_text().strip() != 'InfiniBand':
            continue
        gid = ipaddress.IPv6Address((port / 'gids/0').read_text().strip())
        devices.append({
            'device': path.name,
            'node_guid': (path / 'node_guid').read_text().strip(),
            'port_guid': '0x' + gid.packed[8:].hex(),
            'state': (port / 'state').read_text().strip(),
            'physical_state': (port / 'phys_state').read_text().strip(),
            'lid': int((port / 'lid').read_text().strip(), 0),
            'gid': str(gid),
            'pkeys': [p.read_text().strip() for p in sorted((port / 'pkeys').glob('*'))],
        })
    if len(devices) != 1:
        raise RuntimeError(f'Expected one native InfiniBand HCA; found {len(devices)}')
    if not list(Path('/dev/infiniband').glob('uverbs*')):
        raise RuntimeError('The stock driver did not create a uverbs interface')
    if not list(Path('/dev/infiniband').glob('umad*')):
        raise RuntimeError('The stock driver did not create a umad interface')
    return devices[0]


def setup(endpoint):
    for module in ('mlx5_core', 'mlx5_ib', 'ib_umad', 'ib_uverbs'):
        subprocess.run(['modprobe', module], check=True)
    if endpoint not in ('a', 'b', 'c', 'd'):
        raise ValueError(f'Unsupported fixture endpoint: {endpoint}')
    index = ord(endpoint) - ord('a') + 1
    mac = f'02:49:42:00:00:0{index}'
    interfaces = [p.name for p in Path('/sys/class/net').glob('*')
                  if (p / 'address').read_text().strip() == mac]
    if len(interfaces) != 1:
        raise RuntimeError(f'Expected one management Ethernet interface with MAC {mac}')
    subprocess.run(['ip', 'link', 'set', interfaces[0], 'up'], check=True)
    subprocess.run(['ip', 'address', 'replace', f'198.18.49.{index}/24',
                    'dev', interfaces[0]], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('setup', 'discover'))
    parser.add_argument('endpoint', nargs='?', choices=('a', 'b', 'c', 'd'))
    args = parser.parse_args()
    if args.action == 'setup':
        if args.endpoint is None:
            parser.error('setup requires an endpoint')
        setup(args.endpoint)
    print(json.dumps(discover(), sort_keys=True))


if __name__ == '__main__':
    main()
