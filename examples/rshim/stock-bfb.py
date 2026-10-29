#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Fetch or verify the unchanged, pinned NVIDIA BFB used by the examples."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def verify(path, digest):
    checksum = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            checksum.update(block)
    actual = checksum.hexdigest()
    if actual != digest:
        raise ValueError(f'BFB checksum mismatch: {path}; expected {digest}, found {actual}')


def fetch(cache, pin):
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    destination = cache / pin['filename']
    if destination.exists():
        verify(destination, pin['sha256'])
        return destination
    with tempfile.TemporaryDirectory(prefix='.bfb-', dir=cache) as temporary:
        staged = Path(temporary) / 'download'
        subprocess.run(['curl', '--fail', '--location', '--retry', '3',
                        '--connect-timeout', '30', '--max-time', '1800',
                        '--proto', '=https', '--proto-redir', '=https',
                        '--output', str(staged), pin['url']], check=True)
        verify(staged, pin['sha256'])
        staged.replace(destination)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--cache', type=Path)
    action.add_argument('--verify', type=Path)
    args = parser.parse_args()
    pin = json.loads(Path(__file__).with_suffix('.json').read_text())
    if args.verify:
        verify(args.verify, pin['sha256'])
        print(f'Verified stock NVIDIA BFB: {args.verify}')
    else:
        print(fetch(args.cache, pin))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f'Cannot prepare stock BFB: {error}')
