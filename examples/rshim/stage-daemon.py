#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Copy the library's daemon build inputs into an image context."""
import json
from pathlib import Path
import shutil
import sys


def stage(source, destination):
    source, destination = Path(source).resolve(), Path(destination)
    for name in ('build.sh', 'source.env', 'prepare-source.py', 'src/rshim_dma.c',
                 'src/rshim_dma.h', 'src/rshim_dma_vfio.c', 'src/rshim_dma_vfio.h'):
        if not (source / name).is_file():
            raise ValueError(f'missing RShim DMA build input: {source / name}; '
                             'select a library checkout with devices/rshim/guest')
    files = {p.relative_to(source).as_posix(): p for p in source.rglob('*')
             if p.is_file() and not ({'__pycache__', 'output', '.git'} & set(p.relative_to(source).parts))}
    for path in files.values():
        if not path.resolve().is_relative_to(source):
            raise ValueError(f'RShim build input escapes its source directory: {path}')
    manifest = destination / '.rshim-inputs.json'
    previous = json.loads(manifest.read_text()) if manifest.exists() else []
    for name in previous:
        if Path(name).is_absolute() or '..' in Path(name).parts:
            raise ValueError(f'invalid staged RShim input: {name}')
    destination.mkdir(parents=True, exist_ok=True)
    for name, path in files.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    for name in set(previous) - files.keys():
        (destination / name).unlink(missing_ok=True)
    manifest.write_text(json.dumps(sorted(files)) + '\n')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise ValueError('usage: stage-daemon.py CORE_GUEST_DIRECTORY IMAGE_INPUT_DIRECTORY')
        stage(*sys.argv[1:])
    except (OSError, ValueError) as error:
        sys.exit(f'Cannot stage RShim daemon: {error}')
