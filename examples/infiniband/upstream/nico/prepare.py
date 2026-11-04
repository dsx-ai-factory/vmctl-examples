#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Stage verified NICo source, toolchain and caller before vm hashes the image."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import urllib.request

HERE = Path(__file__).resolve().parent


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(offline=False, cache=None, source_archive=None):
    inputs = HERE / 'build/inputs'
    inputs.mkdir(parents=True, exist_ok=True)
    pins = json.loads((HERE / 'sources.json').read_text())
    for source in pins['sources']:
        target = inputs / source['file']
        if target.is_file():
            if digest(target) != source['sha256']:
                raise ValueError('Input SHA256 mismatch: ' + str(target))
            continue
        cached = source_archive if source['file'] == 'nico-source.tar.gz' and source_archive else cache / source['file'] if cache else None
        temporary = target.with_name(target.name + '.partial')
        try:
            if cached and cached.is_file():
                shutil.copyfile(cached, temporary)
            elif offline:
                raise FileNotFoundError('Missing pinned build input: ' + str(target))
            else:
                print('Fetching', source['url'], flush=True)
                with urllib.request.urlopen(source['url'], timeout=120) as response, temporary.open('wb') as output:
                    shutil.copyfileobj(response, output)
            if digest(temporary) != source['sha256']:
                raise ValueError('Input SHA256 mismatch: ' + source['file'])
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    files = {}
    with tarfile.open(inputs / 'nico-source.tar.gz', 'r:gz') as archive:
        for member in archive:
            relative = PurePosixPath(*PurePosixPath(member.name).parts[1:])
            if not member.isfile():
                continue
            if relative.is_absolute() or '..' in relative.parts or str(relative) in ('.', ''):
                raise ValueError('Invalid upstream archive member: ' + member.name)
            if '\n' in str(relative) or '\\' in str(relative):
                raise ValueError('Unsupported checksum filename: ' + member.name)
            with archive.extractfile(member) as stream:
                files[str(relative)] = hashlib.file_digest(stream, 'sha256').hexdigest()
    if 'crates/host-support/src/hardware_enumeration.rs' not in files or 'Cargo.lock' not in files:
        raise ValueError('Pinned archive is missing the discovery source or lockfile')
    (inputs / 'nico-source-files.sha256').write_text(''.join(
        f'{sha}  /opt/upstream/nico/source/{name}\n' for name, sha in sorted(files.items())))
    (inputs / 'nico-source-files.json').write_text(json.dumps(files, indent=2) + '\n')
    (inputs / 'nico-sources.json').write_text(json.dumps(pins, indent=2) + '\n')
    (inputs / 'nico-inputs.sha256').write_text(''.join(
        f'{source["sha256"]}  /tmp/{source["file"]}\n' for source in pins['sources']))
    for name in ('discovery.rs', 'build-nico.sh', 'check-discovery.py'):
        shutil.copyfile(HERE / name, inputs / name)
    print(f'Prepared {len(files)} pristine upstream files and the authored caller in {inputs}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--source-archive', type=Path)
    args = parser.parse_args()
    prepare(args.offline, args.cache, args.source_archive)
