#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Publish the unchanged vendor BFB through the lab's existing OCI artifact store."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def publish(bfb, host=None, pin=None):
    pin = pin or json.loads(Path('/usr/share/nico-local/rshim/stock-bfb.json').read_text())
    checksum = digest(bfb)
    if checksum != pin['sha256']:
        raise ValueError(f'stock BFB checksum mismatch: expected {pin["sha256"]}, found {checksum}')
    metadata = Path(os.environ.get('NICO_LOCAL_INSTALL_IMAGE_METADATA_ROOT', '/usr/share/nico-local/install-images'))
    target = os.environ.get('NICO_LOCAL_PXE_ARTIFACT_IMAGE', 'localhost:32000/nico/nvmetal-carbide:nico-local-pxe-artifacts')
    with tempfile.TemporaryDirectory(prefix='nico-stock-bfb-') as temporary:
        layer = Path(temporary)
        image = layer / 'dpu-image/layers' / checksum
        image.mkdir(parents=True)
        shutil.copyfile(bfb, image / 'disk.bfb')
        identity = {'dpu': ('sha256:' + checksum, checksum)}
        if host is not None:
            root = layer / 'host-image'
            root.mkdir()
            with tarfile.open(host, 'r:gz') as archive:
                archive.extractall(root, filter='data')
            top = json.loads((root / 'manifest.json').read_text())['topHash']
            if not top.startswith('sha256:') or len(top) != 71 or any(c not in '0123456789abcdef' for c in top[7:]):
                raise ValueError('invalid managed host image digest')
            identity['host'] = (top, digest(root / 'layers' / top[7:] / 'disk.qcow2'))
        # Preserve the artifact service's metadata contract for both payloads,
        # including clients that read it over HTTP rather than on the lab VM.
        for kind, (top, sha) in identity.items():
            directory = layer / f'{kind}-image'
            (directory / 'top-hash').write_text(top + '\n')
            (directory / 'layer-sha256').write_text(sha + '\n')
        command = [os.environ.get('NICO_LOCAL_OCI_APPEND', '/usr/local/libexec/nico-local-oci-append'),
                   '--base-image', os.environ.get('NICO_LOCAL_PXE_STATIC_ARTIFACT_IMAGE', 'localhost:32000/nico/nvmetal-carbide:nico-local-pxe-static'),
                   '--target-image', target, '--layer-dir', str(layer),
                   '--label', 'io.vm.nico-local.dpu-image-sha256=' + checksum]
        if 'host' in identity:
            command += ['--label', 'io.vm.nico-local.host-image-sha256=' + identity['host'][1]]
        subprocess.run(command, check=True)
        # Publish selection metadata only after the artifact publisher succeeds.
        for kind, (top, sha) in identity.items():
            directory = metadata / kind
            directory.mkdir(parents=True, exist_ok=True)
            (directory / 'top-hash').write_text(top + '\n')
            (directory / 'layer-sha256').write_text(sha + '\n')
    print(target)


if __name__ == '__main__':
    try:
        if len(sys.argv) not in (2, 3):
            raise ValueError('usage: publish-stock-bfb.py STOCK_BFB [HOST_IMAGE.vmi]')
        publish(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) == 3 else None)
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as error:
        sys.exit(f'Cannot publish stock BFB: {error}')
