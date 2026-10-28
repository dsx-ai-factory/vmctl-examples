#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Select the matching released DMS base and override only its image reference."""
from pathlib import Path
import re
import sys

import yaml


def prepare(path, version, replacement):
    path = Path(path)
    defaults = yaml.safe_load(path.read_text())
    original = defaults.get('dmsImage') if isinstance(defaults, dict) else None
    if (not isinstance(original, str) or not re.fullmatch(r'[a-zA-Z0-9._:/-]+', original)
            or not original.endswith(':' + version)):
        raise ValueError(f'DMS image does not match released DPF {version}: {original!r}')
    if not re.fullmatch(r'[a-zA-Z0-9._:/-]+', replacement) or not replacement.endswith(':' + version):
        raise ValueError(f'patched DMS image must use the matching DPF version: {replacement!r}')
    defaults['dmsImage'] = replacement
    path.write_text(yaml.safe_dump(defaults, sort_keys=False))
    return original


if __name__ == '__main__':
    try:
        if len(sys.argv) != 4:
            raise ValueError('usage: prepare-defaults.py DEFAULTS_YAML DPF_VERSION DMS_IMAGE')
        print(prepare(*sys.argv[1:]))
    except (OSError, ValueError, yaml.YAMLError) as error:
        sys.exit(f'Cannot prepare RShim DMS release defaults: {error}')
