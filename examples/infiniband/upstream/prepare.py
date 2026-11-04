#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Explicitly fetch and verify pinned inputs before vm hashes the build context."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import urllib.request

HERE = Path(__file__).resolve().parent


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify(path, expected):
    if sha256(path) != expected:
        raise ValueError(f'SHA256 mismatch for {path}; remove the corrupt input and prepare again')


def runtime_sources(inputs):
    """Hash pristine test sources directly from verified archives, without extraction."""
    result = {}
    for archive, destination, suffixes in (
        ('rdma-core.tar.gz', '/opt/upstream/rdma-core', ('.py',)),
        ('google-rdma-unit-test.tar.gz', '/opt/upstream/google-rdma-unit-test', ('.cc', '.h')),
    ):
        with tarfile.open(inputs / archive, 'r:gz') as source:
            for member in source.getmembers():
                parts = PurePosixPath(member.name).parts[1:]
                if not member.isfile() or not parts or '..' in parts:
                    continue
                relative = PurePosixPath(*parts)
                if relative.suffix not in suffixes:
                    continue
                if archive == 'rdma-core.tar.gz' and parts[0] != 'tests':
                    continue
                result[str(PurePosixPath(destination) / relative)] = hashlib.sha256(
                    source.extractfile(member).read()).hexdigest()
    if not result:
        raise ValueError('The pinned archives contained no test sources')
    return dict(sorted(result.items()))


def prepare(inputs, cache=None, offline=False):
    pins = json.loads((HERE / 'sources.json').read_text())
    inputs.mkdir(parents=True, exist_ok=True)
    for source in pins['sources']:
        target = inputs / source['file']
        if target.exists():
            verify(target, source['sha256'])
            continue
        cached = cache / source['file'] if cache else None
        temporary = target.with_suffix(target.suffix + '.partial')
        try:
            if cached and cached.is_file():
                verify(cached, source['sha256'])
                shutil.copyfile(cached, temporary)
            elif offline:
                raise FileNotFoundError(f'Missing verified input: {target}')
            else:
                print('Fetching', source['url'], flush=True)
                with urllib.request.urlopen(source['url'], timeout=120) as response, temporary.open('wb') as output:
                    shutil.copyfileobj(response, output)
            verify(temporary, source['sha256'])
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    (inputs / 'upstream-sources.json').write_text(json.dumps(pins, indent=2) + '\n')
    (inputs / 'upstream.sha256').write_text(''.join(
        f'{source["sha256"]}  /tmp/{source["file"]}\n' for source in pins['sources']))
    (inputs / 'runtime-sources.json').write_text(json.dumps(runtime_sources(inputs), indent=2) + '\n')
    shutil.copyfile(HERE / 'build-google.sh', inputs / 'build-google.sh')
    print('Prepared verified, self-contained build inputs:', inputs)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, help='Reuse verified archives from this directory')
    parser.add_argument('--offline', action='store_true', help='Require cached inputs; do not download')
    args = parser.parse_args()
    prepare(HERE / 'build/inputs', args.cache, args.offline)
