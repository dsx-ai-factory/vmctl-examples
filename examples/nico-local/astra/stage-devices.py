#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Stage auxiliary device modules with the composed workspace's Core source."""
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def stage(workspace, output):
    if 'module github.com/NVIDIA/vmctl\n' not in (workspace / 'go.mod').read_text():
        raise ValueError('Run from the composed source workspace with its pinned Core')
    for name in ('power_reset_controller', 'nvidia_gpu', 'bf4', 'connectx9'):
        destination = output / name
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(workspace / 'devices' / name, destination,
                        ignore=shutil.ignore_patterns('.git', '__pycache__'))
        core = destination / 'deps/core'
        core.mkdir(parents=True)
        for filename in ('go.mod', 'go.sum', 'devicesdk.go'):
            shutil.copy2(workspace / filename, core / filename)
        for directory in ('pkg', 'internal'):
            shutil.copytree(workspace / directory, core / directory)
        if name in ('bf4', 'connectx9'):
            for source, target in (('shared', 'deps/mlx5'), ('docaflow', 'docaflow')):
                shutil.copytree(workspace / 'devices/mlx5' / source, destination / target,
                                ignore=shutil.ignore_patterns('.git', '__pycache__'))
            shutil.copy2(workspace / 'LICENSE', destination / 'docaflow/LICENSE')
            subprocess.run([sys.executable, str(destination / 'deps/mlx5/dpalibrary/prepare.py')], check=True)
        manifest = destination / 'go.mod'
        text = manifest.read_text()
        old = 'replace github.com/NVIDIA/vmctl => ../../deps/vmctl'
        if text.count(old) != 1:
            raise ValueError(f'Unexpected Core dependency in {name}')
        text = text.replace(old, 'replace github.com/NVIDIA/vmctl => ./deps/core')
        text = text.replace('=> ../mlx5/shared', '=> ./deps/mlx5')
        text = text.replace('=> ../mlx5/docaflow', '=> ./docaflow')
        manifest.write_text(text)


if __name__ == '__main__':
    stage(HERE.parents[2], HERE / 'output/devices')
