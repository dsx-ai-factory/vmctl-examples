#!/usr/bin/python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Send the real guest ready event to the experimental virtual boot port."""

import ctypes
import mmap
from pathlib import Path
import sys


def signal_ready(root=Path('/sys/bus/pci/devices')):
    matches = []
    for entry in root.iterdir():
        try:
            if (entry / 'vendor').read_text().strip() == '0x1af4' and (entry / 'device').read_text().strip() == '0x10f5':
                matches.append(entry)
        except OSError:
            continue
    if len(matches) != 1:
        raise RuntimeError(f'expected one virtual boot device, found {len(matches)}')
    # No kernel driver binds this prototype, so enable its BAR before mmap.
    enable = matches[0] / 'enable'
    if enable.exists() and enable.read_text().strip() == '0':
        enable.write_text('1\n')
    with (matches[0] / 'resource0').open('r+b', buffering=0) as resource:
        with mmap.mmap(resource.fileno(), 4096, access=mmap.ACCESS_WRITE) as bar:
            # A single aligned 32-bit store is required for PCI MMIO on Arm.
            register = ctypes.c_uint32.from_buffer(bar)
            register.value = 5
            del register


if __name__ == '__main__':
    try:
        signal_ready()
    except (OSError, ValueError, RuntimeError) as error:
        print(f'nico-mctp-ready: {error}', file=sys.stderr)
        sys.exit(1)
