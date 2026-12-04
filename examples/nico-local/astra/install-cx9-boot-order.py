#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Install CX9-only boot ordering on both DPUs before their next normal reboot."""
import json
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def addresses(placement):
    selected = [p['astra_placement']['pci_address'] for p in placement if p.get('nic_type') == 'CX9']
    if len(selected) != 32 or len(set(selected)) != 32 or {'0000:03:00.0', '0000:03:00.1'} & set(selected):
        raise ValueError('expected exactly 32 distinct CX9 functions and no BF4 functions')
    return selected


def main():
    placements = json.loads((HERE / 'placement-nics.json').read_text())
    selected = {n: addresses(placements[str(n)]) for n in (1, 2)}
    with tempfile.TemporaryDirectory() as directory:
        for n in (1, 2):
            name = f'nico-local-dpf-dpu-{n}'
            config = Path(directory) / 'cx9-addresses.json'
            config.write_text(json.dumps(selected[n]))
            script = '/tmp/vmctl-configure-cx9-after-driver.py'
            remote_config = '/tmp/vmctl-cx9-addresses.json'
            try:
                subprocess.run(['vm', 'cp', str(HERE / 'configure-cx9-after-driver.py'), name + ':' + script], check=True)
                subprocess.run(['vm', 'cp', str(config), name + ':' + remote_config], check=True)
                subprocess.run(['vm', 'shell', name, '--', 'sudo', '-n', 'python3', script, '--install', remote_config], check=True)
            finally:
                subprocess.run(['vm', 'shell', name, '--', 'sudo', '-n', 'rm', '-f', script, remote_config], check=True)


if __name__ == '__main__':
    main()
