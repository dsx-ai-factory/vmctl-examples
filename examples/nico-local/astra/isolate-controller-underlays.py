#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Keep fixture fabric discovery traffic inside the controller's lab routing policy."""
import argparse
from pathlib import Path
import shutil
import subprocess

PREFIXES = [f'100.{octet}.0.0/24' for octet in (96, 97, 98, 99, 104, 105, 106, 107)]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true')
    args = parser.parse_args()
    if args.install:
        destination = Path('/usr/local/libexec/nico-astra-isolate-underlays')
        shutil.copyfile(Path(__file__).resolve(), destination)
        destination.chmod(0o755)
        unit = Path('/etc/systemd/system/nico-astra-isolate-underlays.service')
        unit.write_text('''[Unit]
Description=NICo ASTRA controller fixture underlay routes
After=network-online.target vm-nico-configure-runtime.service
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /usr/local/libexec/nico-astra-isolate-underlays
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
''')
        subprocess.run(['systemctl', 'daemon-reload'], check=True)
        subprocess.run(['systemctl', 'enable', '--now', unit.name], check=True)
        return
    # Actual tenant packets use the fabric-router namespaces. The controller
    # accesses BMCs on the OOB network and must never send these fixture prefixes
    # through its general-purpose NAT egress interface.
    for prefix in PREFIXES:
        subprocess.run(['ip', 'route', 'replace', 'unreachable', prefix], check=True)
    print('Installed controller unreachable routes for eight fixture fabric prefixes')

if __name__ == '__main__':
    main()
