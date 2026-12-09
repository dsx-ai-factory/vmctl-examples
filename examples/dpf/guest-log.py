#!/usr/bin/python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Write guest-provided RShim log messages through the virtual UART."""
import base64
import os
import subprocess
import sys


def encode(arguments):
    message = ' '.join(arguments).encode('ascii')
    if not 1 <= len(message) <= 900 or any(byte < 32 or byte > 126 for byte in message):
        raise ValueError('RShim log message must contain 1 through 900 printable ASCII bytes')
    return b'\x1b]777;vmctl-rshim;0;' + base64.b64encode(message) + b'\x07\n'


def main():
    try:
        output = encode(sys.argv[1:])
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
        if os.environ.get('NICO_MCTP_BOOT_SIGNAL') == '1' and ' '.join(sys.argv[1:]) == 'DPU is ready':
            try:
                subprocess.run(['/usr/local/libexec/nico-mctp-ready'], timeout=5, check=True)
            except (OSError, subprocess.SubprocessError) as error:
                print(f'rshim-bfrshlog: boot signal failed: {error}', file=sys.stderr)
    except (ValueError, OSError) as error:
        print(f'rshim-bfrshlog: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
