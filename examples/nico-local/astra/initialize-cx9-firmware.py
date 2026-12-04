#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Initialize empty CX9 modeled flash using the pinned full MFT input image."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
IMAGE_SHA256 = 'a03190a904f2b46428871d5df69b3cc570077fc7e06899ca330221755f77e22b'
VERSION = '82.48.1886'
PSID = 'MT_0000001774'
GUEST_IMAGE = '/tmp/nico-cx9-factory-full.bin'


def needs_initialization(query, mac):
    def field(name):
        match = re.search(r'^' + re.escape(name) + r':\s*([^\r\n]+)', query, re.MULTILINE)
        return match[1].strip() if match else None
    if field('PSID') != PSID or (field('Base MAC') or '').split()[:1] != [mac.replace(':', '')]:
        raise ValueError('CX9 query does not match the expected board MAC and PSID')
    version = field('FW Version')
    if version == VERSION:
        return False
    if version not in (None, 'N/A', '0.0.0'):
        raise ValueError('Existing CX9 firmware must be updated explicitly: ' + version)
    return True


def program_card(node, placement, output):
    address = placement['astra_placement']['pci_address']
    name = f'nico-local-dpf-dpu-{node}'
    base = ['vm', 'shell', name, '--', 'sudo', 'flint', '--device', address]
    tag = f'host{node}-{address.replace(":", "-")}'
    def query(suffix):
        result = subprocess.run(base + ['query'], capture_output=True, text=True, check=True, timeout=90)
        (output / f'{tag}-{suffix}.log').write_text(result.stdout + result.stderr)
        return result.stdout
    if not needs_initialization(query('before'), placement['mac_address']):
        print('MATCH', tag, VERSION, flush=True)
        return tag
    print('PROGRAM', tag, flush=True)
    with (output / f'{tag}-burn.log').open('w') as log:
        subprocess.run(base + ['--image', GUEST_IMAGE, '--yes', 'burn'], stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=900)
    if needs_initialization(query('after'), placement['mac_address']):
        raise RuntimeError('Firmware write was not reflected by MFT: ' + tag)
    print('PASS', tag, VERSION, flush=True)
    return tag


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    with args.image.open('rb') as image:
        if args.image.stat().st_size != 67108864 or hashlib.file_digest(image, 'sha256').hexdigest() != IMAGE_SHA256:
            raise ValueError('Full CX9 firmware image does not match its pin')
    placements = json.loads((HERE / 'placement-nics.json').read_text())
    cards = [(node, p) for node in (1, 2) for p in placements[str(node)]
             if p.get('nic_type') == 'CX9' and p['astra_placement']['hw_plane'] == 0]
    if len(cards) != 16 or len({(n, p['astra_placement']['pci_address']) for n, p in cards}) != 16:
        raise ValueError('Expected 16 distinct primary CX9 management functions')
    args.output.mkdir(parents=True, exist_ok=False)
    for node in (1, 2):
        subprocess.run(['vm', 'cp', str(args.image), f'nico-local-dpf-dpu-{node}:{GUEST_IMAGE}'], check=True)
    # Keep DPF from initiating a reset while another card is being programmed.
    for node in (1, 2):
        subprocess.run(['vm', 'shell', f'nico-local-dpf-dpu-{node}', '--', 'sudo', 'systemctl', 'stop', 'dpu-agent'], check=True)
    passed, failures = [], []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(program_card, n, p, args.output) for n, p in cards]
            for future in concurrent.futures.as_completed(futures):
                try:
                    passed.append(future.result())
                except Exception as error:
                    failures.append(str(error))
        (args.output / 'results.json').write_text(json.dumps({'passed': sorted(passed), 'failures': failures,
            'image_sha256': IMAGE_SHA256, 'vendor_firmware_executed': False}, indent=2) + '\n')
        if failures:
            raise RuntimeError('CX9 initialization failed: ' + '; '.join(failures))
        subprocess.run([sys.executable, str(HERE / 'install-cx9-boot-order.py')], check=True)
        print('All 16 CX9 flash selections match; reset the DPUs to load running metadata.', flush=True)
    finally:
        for node in (1, 2):
            subprocess.run(['vm', 'shell', f'nico-local-dpf-dpu-{node}', '--', 'rm', '-f', GUEST_IMAGE], check=True)


if __name__ == '__main__':
    main()
