#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Configure the MAC-bound virtual DPU OOB interface; --offline prepares next boot."""
import argparse
import json
from pathlib import Path
import subprocess


def write_configuration(root, node, links):
    if node not in (1, 2):
        raise ValueError('Expected ASTRA node 1 or 2')
    mac = f'02:00:00:{node:02x}:00:03'
    matches = [link['ifname'] for link in links if link.get('address') == mac]
    if len(matches) != 1:
        raise ValueError(f'Expected one OOB interface for {mac}, found {matches}')
    name = matches[0]
    if any(link['ifname'] == 'oob_net0' and link.get('address') != mac for link in links):
        raise ValueError('oob_net0 already belongs to a different interface')
    link_file = root / 'etc/systemd/network/10-vmctl-oob.link'
    netplan = root / 'etc/netplan/95-vmctl-oob.yaml'
    link_file.parent.mkdir(parents=True, exist_ok=True)
    netplan.parent.mkdir(parents=True, exist_ok=True)
    link_file.write_text(f'[Match]\nMACAddress={mac}\n[Link]\nName=oob_net0\n')
    netplan.write_text(f'''network:
  version: 2
  renderer: networkd
  ethernets:
    oob_net0:
      match:
        macaddress: "{mac}"
      set-name: oob_net0
      dhcp4: true
      dhcp6: false
      optional: true
''')
    netplan.chmod(0o600)
    return name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('node', type=int, choices=(1, 2))
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    links = json.loads(subprocess.check_output(['ip', '-j', 'link']))
    name = write_configuration(Path('/'), args.node, links)
    subprocess.run(['netplan', 'generate'], check=True)
    if args.offline:
        return
    if name != 'oob_net0':
        subprocess.run(['ip', 'link', 'set', name, 'down'], check=True)
        subprocess.run(['ip', 'link', 'set', name, 'name', 'oob_net0'], check=True)
    subprocess.run(['netplan', 'apply'], check=True)
    subprocess.run(['networkctl', 'reconfigure', 'oob_net0'], check=True)
    subprocess.run(['ip', '-brief', 'address', 'show', 'dev', 'oob_net0'], check=True)


if __name__ == '__main__':
    main()
