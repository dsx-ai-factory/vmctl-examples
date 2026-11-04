#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Bounded stock-sysfs lifecycle actions for the one explicitly selected HCA."""
import argparse
import json
from pathlib import Path
import re
import time

SYSFS = Path('/sys')
PROCFS = Path('/proc')


def reset_capabilities(config):
    """Read conventional PCI capabilities, without touching device registers."""
    if len(config) != 256:
        raise RuntimeError('Expected 256 bytes of PCI configuration space')
    result = dict(flr=False, af_flr=False)
    if not int.from_bytes(config[6:8], 'little') & 0x10:
        return result
    offset, visited = config[0x34] & 0xfc, set()
    while offset:
        if offset < 0x40 or offset > 0xfc or offset in visited:
            raise RuntimeError('Invalid or cyclic PCI capability chain')
        visited.add(offset)
        kind = config[offset]
        if kind == 0x10:
            if offset + 12 > len(config):
                raise RuntimeError('Truncated PCI Express capability')
            result['flr'] = bool(int.from_bytes(config[offset + 4:offset + 8], 'little') & 0x10000000)
        elif kind == 0x13:
            if offset + 6 > len(config):
                raise RuntimeError('Truncated PCI Advanced Features capability')
            result['af_flr'] = bool(config[offset + 3] & 0x02)
        offset = config[offset + 1] & 0xfc
    return result


def environment(pci):
    # Boot identity, unrelated PCI bindings and non-IB network identities must
    # survive each operation. Successful helper RPCs also exercise the guest
    # control channel while the HCA is unbound and immediately after the reset.
    others = {}
    for device in sorted((SYSFS / 'bus/pci/devices').iterdir()):
        if device.name != pci:
            others[device.name] = dict(
                vendor=(device / 'vendor').read_text().strip(),
                device=(device / 'device').read_text().strip(),
                driver=(device / 'driver').resolve().name if (device / 'driver').exists() else None)
    network = {}
    for interface in sorted((SYSFS / 'class/net').iterdir()):
        if pci not in interface.resolve().parts:
            network[interface.name] = dict(address=(interface / 'address').read_text().strip(),
                                          operstate=(interface / 'operstate').read_text().strip())
    return dict(boot_id=(PROCFS / 'sys/kernel/random/boot_id').read_text().strip(),
                other_pci=others, other_network=network)


def inspect(pci):
    if not re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]', pci):
        raise ValueError('Invalid PCI function identifier')
    device = SYSFS / 'bus/pci/devices' / pci
    if (device / 'vendor').read_text().strip() != '0x15b3' or (device / 'device').read_text().strip() != '0x1017':
        raise ValueError('Refusing lifecycle action on a device other than the modeled mlx5 HCA')
    driver = (device / 'driver').resolve().name if (device / 'driver').exists() else None
    methods = (device / 'reset_method').read_text().split() if (device / 'reset_method').exists() else []
    with (device / 'config').open('rb') as source:
        capabilities = reset_capabilities(source.read(256))
    return dict(pci=pci, driver=driver, reset_exists=(device / 'reset').exists(),
                reset_methods=methods, function_reset=next((method for method in ('flr', 'af_flr') if method in methods), None),
                reset_capabilities=capabilities,
                infiniband_devices=sorted(p.name for p in (device / 'infiniband').glob('*')))


def function_reset(device, before):
    if before['driver'] is not None:
        raise RuntimeError('Function reset requires the driver to be unbound first')
    method = before['function_reset']
    if not before['reset_exists'] or method not in ('flr', 'af_flr'):
        raise RuntimeError('No explicit PCI function-reset method is available')
    if before['reset_capabilities'].get(method) is not True:
        raise RuntimeError('Selected function-reset method is absent from PCI capabilities')
    evidence = dict(requested_method=method, reset_write_completed=False)
    # Never fall back to a secondary-bus reset that could affect other devices.
    try:
        (device / 'reset_method').write_text(method)
        evidence['selected_methods'] = (device / 'reset_method').read_text().split()
        if evidence['selected_methods'] != [method]:
            raise RuntimeError('Kernel did not select only the requested function-reset method')
        (device / 'reset').write_text('1')
        evidence['reset_write_completed'] = True
    finally:
        (device / 'reset_method').write_text(' '.join(before['reset_methods']))
    evidence['restored_methods'] = (device / 'reset_method').read_text().split()
    if evidence['restored_methods'] != before['reset_methods']:
        raise RuntimeError('Function-reset method preference was not restored')
    return evidence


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
        pci = (SYSFS / 'class/infiniband' / args.device / 'device').resolve().name
    before = inspect(pci)
    surroundings_before = environment(pci)
    device = SYSFS / 'bus/pci/devices' / pci
    reset = None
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
        (SYSFS / 'bus/pci/drivers/mlx5_core/bind').write_text(pci)
        deadline = time.monotonic() + 20
        while True:
            after = inspect(pci)
            if after['driver'] == 'mlx5_core' and len(after['infiniband_devices']) == 1:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError('Driver did not create one HCA within 20s of bind')
            time.sleep(0.1)
    elif args.action == 'function-reset':
        reset = function_reset(device, before)
        after = inspect(pci)
        if after['driver'] is not None:
            raise RuntimeError('Function reset unexpectedly rebound the driver')
    else:
        after = before
    surroundings_after = environment(pci)
    if surroundings_before != surroundings_after:
        raise RuntimeError('Guest boot identity or unrelated PCI/network state changed during lifecycle action')
    print(json.dumps(dict(action=args.action, before=before, after=after, completed=True, reset=reset,
                         environment_before=surroundings_before, environment_after=surroundings_after), sort_keys=True))


if __name__ == '__main__':
    main()
