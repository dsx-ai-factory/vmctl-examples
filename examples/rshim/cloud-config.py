#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Normalize DPF 26.4's generated seed for the stock BFB's cloud-init schema."""
from pathlib import Path
import sys
import yaml


def normalize(text):
    config = yaml.safe_load(text)
    if not isinstance(config, dict):
        raise ValueError('DPF cloud-config must be a mapping')
    # This old top-level logging option is no longer accepted by cloud-init.
    debug = config.pop('debug', None)
    if debug not in (None, {'verbose': True}):
        raise ValueError('unexpected DPF cloud-config debug settings')
    # DPF interpolates flavor permissions without quoting. Preserve their
    # octal value while emitting the string required by modern cloud-init.
    for entry in config.get('write_files', []):
        mode = entry.get('permissions')
        if type(mode) is int:
            if not 0 <= mode <= 0o7777:
                raise ValueError('DPF write_files permission is out of range')
            entry['permissions'] = f'{mode:04o}'
    return '#cloud-config\n' + yaml.safe_dump(config, sort_keys=False)


if __name__ == '__main__':
    try:
        path = Path('/var/lib/cloud/seed/nocloud-net/user-data')
        path.write_text(normalize(path.read_text()))
    except (OSError, ValueError, yaml.YAMLError) as error:
        sys.exit(f'Cannot normalize DPF cloud-config: {error}')
