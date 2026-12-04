#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Read-only guest qualification of SF MACs using auxiliary-device identity."""
import collections
import json
from pathlib import Path
import subprocess


def verify(ports, sysfs=Path('/sys')):
    seen = collections.defaultdict(list)
    checked = []
    for key, port in ports.items():
        function = port.get('function', {})
        if function.get('state') != 'active':
            raise ValueError(f'{key}: SF is not active')
        auxiliary = port.get('aux_dev', '')
        if not auxiliary.startswith('mlx5_core.sf.') or '/' in auxiliary:
            raise ValueError(f'{key}: missing or invalid SF auxiliary identity')
        paths = list((sysfs / 'bus/auxiliary/devices' / auxiliary / 'net').glob('*/address'))
        if len(paths) != 1:
            raise ValueError(f'{key}: expected one netdev under {auxiliary}, found {len(paths)}')
        mac = paths[0].read_text().strip().lower()
        if mac == '00:00:00:00:00:00' or mac != function.get('hw_addr', '').lower():
            raise ValueError(f'{key}: programmed MAC differs from its own auxiliary netdev MAC')
        seen[mac].append(key)
        checked.append({'port': key, 'auxiliary': auxiliary, 'netdev': paths[0].parent.name, 'mac': mac})
    duplicates = {mac: keys for mac, keys in seen.items() if len(keys) > 1}
    if duplicates:
        raise ValueError('duplicate SF MACs: ' + json.dumps(duplicates, sort_keys=True))
    if not checked:
        raise ValueError('no active SFs found')
    return checked


if __name__ == '__main__':
    ports = json.loads(subprocess.check_output(['mlnx-sf', '-a', 'show', '-j'], text=True))
    print(json.dumps({'verified': verify(ports)}, indent=2))
