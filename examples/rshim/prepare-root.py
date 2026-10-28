#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Stage the pinned ARM64 root recipe for native KVM example builds."""
from pathlib import Path
import re
import shutil
import sys


def prepare(source, destination):
    source, destination = Path(source), Path(destination)
    recipe = (source / 'build/Image.pkr.hcl').read_text()
    recipe, count = re.subn(r'cpu_model\s*=\s*"cortex-a72"', 'cpu_model = "host"', recipe)
    if count != 1:
        raise ValueError('expected one generic ARM64 root CPU model')
    for name in ('first-boot.sh', 'provision.sh'):
        recipe = recipe.replace(f'"../{name}"', f'"{name}"')
    # Packer reports every file beneath output/ubuntu as an image artifact.
    # Keep diagnostics in a separate directory ignored by vm's context hash.
    recipe = recipe.replace('file:/tmp/vm-library-arm64-serial.log',
                            'file:output/serial.log')
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'output').mkdir(exist_ok=True)
    for name in ('first-boot.sh', 'provision.sh'):
        shutil.copy2(source / name, destination / name)
    (destination / 'Image.pkr.hcl').write_text(recipe)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise ValueError('usage: prepare-root.py LIBRARY_ROOT OUTPUT_BUILD_CONTEXT')
        prepare(*sys.argv[1:])
    except (OSError, ValueError) as error:
        sys.exit(f'Cannot stage native ARM64 root: {error}')
