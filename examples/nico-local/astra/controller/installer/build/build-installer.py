#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Build the ASTRA simulation installer inside the custom controller image recipe."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
VENDOR = 'bf4-os-doca-bundle-3.3.0-1000_26.01_ubuntu-24.04_64k.iso'
VENDOR_SHA256 = 'dd070854e9462c8d2c52428ce54268bb6be01e23c416eb48061a9468b1844433'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def overlay(files):
    """Deterministic newc archive; Linux supports concatenated gzip members."""
    data = bytearray()
    def entry(name, content, mode, ino):
        name = name.encode() + b'\0'
        fields = [ino, mode, 0, 0, 1, 0, len(content), 0, 0, 0, 0, len(name), 0]
        data.extend(b'070701' + ''.join(f'{field:08x}' for field in fields).encode())
        data.extend(name)
        data.extend(b'\0' * (-len(data) % 4))
        data.extend(content)
        data.extend(b'\0' * (-len(data) % 4))
    dirs = sorted({str(parent) for name in files for parent in Path(name).parents if str(parent) != '.'},
                  key=lambda name: (name.count('/'), name))
    for ino, name in enumerate(dirs, 1):
        entry(name, b'', stat.S_IFDIR | 0o755, ino)
    for ino, (name, content) in enumerate(sorted(files.items()), len(dirs) + 1):
        entry(name, content, stat.S_IFREG | 0o644, ino)
    entry('TRAILER!!!', b'', 0, 0)
    return gzip.compress(bytes(data), compresslevel=9, mtime=0)


def derived_name(files, builder):
    inputs = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    inputs['builder'] = hashlib.sha256(builder).hexdigest()
    identity = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:12]
    return VENDOR.removesuffix('.iso') + '-vmctl-' + identity + '.iso'


def build(media, manifest):
    source = media / VENDOR
    if digest(source) != VENDOR_SHA256:
        raise ValueError('Vendor BF4 ISO checksum mismatch; refusing customization')
    current = json.loads(manifest.read_text())
    if current.get(VENDOR) != VENDOR_SHA256:
        raise ValueError('Vendor media manifest does not match pinned installer')
    files = {'etc/bf.cfg': (HERE / 'bf.cfg').read_bytes(),
             'opt/vmctl-astra/configure-installed.py': (HERE / 'configure-installed.py').read_bytes(),
             'opt/vmctl-astra/vmctl-lab-hugepages.service': (HERE / 'vmctl-lab-hugepages.service').read_bytes()}
    derived = derived_name(files, Path(__file__).read_bytes())
    destination = media / derived
    if destination.exists():
        raise FileExistsError(f'Derived installer already exists: {destination}')
    with tempfile.TemporaryDirectory(prefix='astra-installer-') as directory:
        initrd = Path(directory) / 'initrd'
        subprocess.run(['xorriso', '-osirrox', 'on', '-indev', str(source),
                        '-extract', '/bfb/initrd', str(initrd)], check=True)
        with initrd.open('ab') as stream:
            stream.write(overlay(files))
        # Replay the vendor El Torito boot configuration; change only initramfs.
        subprocess.run(['xorriso', '-indev', str(source), '-outdev', str(destination),
                        '-map', str(initrd), '/bfb/initrd', '-boot_image', 'any', 'replay',
                        '-volume_date', 'all_file_dates', '2026010100000000',
                        '-volume_date', 'uuid', '2026010100000000',
                        '-commit', '-end'], check=True,
                       env={**os.environ, 'SOURCE_DATE_EPOCH': '1767225600'})
    output_digest = digest(destination)
    current.pop(VENDOR)
    current[derived] = output_digest
    manifest.write_text(json.dumps(current, indent=2) + '\n')
    provenance = {'version': 1, 'vendor': {'name': VENDOR, 'sha256': VENDOR_SHA256},
                  'derived': {'name': derived, 'sha256': output_digest},
                  'inputs': {p.name: digest(p) for p in sorted(HERE.iterdir()) if p.is_file()}}
    (media / (derived + '.provenance.json')).write_text(json.dumps(provenance, indent=2) + '\n')
    print(f'Built ASTRA simulation installer {derived} sha256:{output_digest}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--media', required=True, type=Path)
    parser.add_argument('--manifest', required=True, type=Path)
    args = parser.parse_args()
    build(args.media, args.manifest)
