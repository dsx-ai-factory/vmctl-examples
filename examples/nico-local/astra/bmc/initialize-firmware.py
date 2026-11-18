#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Load the pinned factory bundle into empty modeled BF4 flash before enrollment."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
BUNDLE = 'nvfw_BF4-DPU_0001_260813.10045310.0_custom_prod-signed.fwpkg'
DEFAULT_URL = 'http://192.168.50.250:18080/' + BUNDLE
SHIM = '/usr/local/libexec/vm-bmc-virsh'


def needs_initialization(state, manifest):
    if state.get('schema') != 1 or state.get('psid') != manifest['psid']:
        raise ValueError('Firmware authority identity does not match the factory manifest')
    if state.get('phase') == 'active' and (state.get('active') or {}).get('sha256') == manifest['sha256'] and not state.get('pending'):
        return False
    if state.get('phase') != 'idle' or state.get('active') or state.get('pending'):
        raise ValueError('Factory initialization requires empty flash; existing firmware must be updated explicitly')
    return True


def validate_bundle(path, manifest):
    with path.open('rb') as source:
        if path.stat().st_size != manifest['size'] or hashlib.file_digest(source, 'sha256').hexdigest() != manifest['sha256']:
            raise ValueError('Factory bundle size or SHA256 does not match the pin')
        for component in manifest['components']:
            source.seek(component['offset'])
            data = source.read(component['size'])
            if len(data) != component['size'] or hashlib.sha256(data).hexdigest() != component['sha256']:
                raise ValueError('Factory component does not match its verified manifest: ' + component['name'])


def guest(manifest_path, url):
    manifest = json.loads(manifest_path.read_text())
    def command(*args):
        return json.loads(subprocess.check_output([SHIM, *args], text=True, timeout=180))
    state = command('firmware-state', 'power-target')
    if not needs_initialization(state, manifest):
        print('Pinned BF4 factory firmware is already active')
        return
    with tempfile.TemporaryDirectory(prefix='bf4-factory-') as directory:
        payload = Path(directory) / 'package.fwpkg'
        with urllib.request.urlopen(url, timeout=60) as response, payload.open('wb') as output:
            remaining = manifest['size'] + 1
            while remaining:
                chunk = response.read(min(1 << 20, remaining))
                if not chunk:
                    break
                output.write(chunk)
                remaining -= len(chunk)
        validate_bundle(payload, manifest)
        staged = command('firmware-stage', 'power-target', str(manifest_path), str(payload))
        if (staged.get('pending') or {}).get('sha256') != manifest['sha256']:
            raise RuntimeError('Firmware authority did not retain the pinned bundle')
        active = command('firmware-activate', 'power-target', manifest['sha256'])
        if needs_initialization(active, manifest):
            raise RuntimeError('Firmware activation was not acknowledged')
        print('Activated verified BF4 factory bundle: ' + manifest['version'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--guest', action='store_true')
    parser.add_argument('--manifest', type=Path, default=HERE / 'factory-firmware.json')
    parser.add_argument('--bundle-url', default=DEFAULT_URL)
    args = parser.parse_args()
    if args.guest:
        guest(args.manifest, args.bundle_url)
        return
    for node in (1, 2):
        machine = f'nico-local-dpf-dpu-bmc-{node}'
        script = '/tmp/nico-initialize-firmware.py'
        manifest = '/tmp/nico-factory-firmware.json'
        subprocess.run(['vm', 'cp', str(Path(__file__).resolve()), f'{machine}:{script}'], check=True)
        subprocess.run(['vm', 'cp', str(args.manifest), f'{machine}:{manifest}'], check=True)
        try:
            subprocess.run(['vm', 'shell', machine, '--', 'sudo', 'python3', script,
                            '--guest', '--manifest', manifest, '--bundle-url', args.bundle_url], check=True)
        finally:
            subprocess.run(['vm', 'shell', machine, '--', 'rm', '-f', script, manifest], check=True)


if __name__ == '__main__':
    main()
