#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Bounded stock-sysfs lifecycle actions for the one explicitly selected HCA."""
import argparse
import json
from pathlib import Path
import re
import time


def inspect(pci):
    if not re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]', pci):
        raise ValueError('Invalid PCI function identifier')
    device = Path('/sys/bus/pci/devices') / pci
    if (device / 'vendor').read_text().strip() != '0x15b3' or (device / 'device').read_text().strip() != '0x1017':
        raise ValueError('Refusing lifecycle action on a device other than the modeled mlx5 HCA')
    driver = (device / 'driver').resolve().name if (device / 'driver').exists() else None
    methods = (device / 'reset_method').read_text().split() if (device / 'reset_method').exists() else []
    return dict(pci=pci, driver=driver, reset_exists=(device / 'reset').exists(),
                reset_methods=methods, function_reset=next((method for method in ('flr', 'af_flr') if method in methods), None),
                infiniband_devices=sorted(p.name for p in (device / 'infiniband').glob('*')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('discover', 'unbind', 'bind', 'function-reset'))
    parser.add_argument('--device')
    parser.add_argument('--pci')
    args = parser.parse_args()
    pci = args.pci
    if pci is None:
        if not args.device or not re.fullmatch(r'[\w-]+', args.device):
            parser.error('discover requires a valid --device or --pci')
        pci = (Path('/sys/class/infiniband') / args.device / 'device').resolve().name
    before = inspect(pci)
    device = Path('/sys/bus/pci/devices') / pci
    if args.action == 'unbind':
        if before['driver'] != 'mlx5_core':
            raise RuntimeError('The selected HCA is not bound to mlx5_core')
        (device / 'driver/unbind').write_text(pci)
        after = inspect(pci)
        if after['driver'] is not None or after['infiniband_devices']:
            raise RuntimeError('Driver/HCA interfaces remain after unbind')
    elif args.action == 'bind':
        if before['driver'] is not None:
            raise RuntimeError('The HCA is already driver-bound')
        Path('/sys/bus/pci/drivers/mlx5_core/bind').write_text(pci)
        deadline = time.monotonic() + 20
        while True:
            after = inspect(pci)
            if after['driver'] == 'mlx5_core' and len(after['infiniband_devices']) == 1:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError('Driver did not create one HCA within 20s of bind')
            time.sleep(0.1)
    elif args.action == 'function-reset':
        if before['driver'] is not None:
            raise RuntimeError('Function reset requires the driver to be unbound first')
        if not before['reset_exists'] or not before['function_reset']:
            raise RuntimeError('No explicit PCI function-reset method is available')
        # Never fall back to a secondary-bus reset that could affect other devices.
        try:
            (device / 'reset_method').write_text(before['function_reset'])
            (device / 'reset').write_text('1')
        finally:
            (device / 'reset_method').write_text(' '.join(before['reset_methods']))
        after = inspect(pci)
        if after['driver'] is not None:
            raise RuntimeError('Function reset unexpectedly rebound the driver')
    else:
        after = before
    print(json.dumps(dict(action=args.action, before=before, after=after, completed=True), sort_keys=True))


if __name__ == '__main__':
    main()
