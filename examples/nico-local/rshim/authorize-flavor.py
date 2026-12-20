#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Keep vm shell usable after stock BFB replaces the original managed disk."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile


def authorize(flavor, key, bridge, *, bf4=False):
    fields = key.split()
    if len(fields) < 2 or fields[0] != 'ssh-ed25519':
        raise ValueError('expected the managed Ed25519 public key')
    base64.b64decode(fields[1], validate=True)
    public_key = ' '.join(fields[:2]) + '\n'
    files = {
        '/home/vm/.ssh/authorized_keys': (public_key, '0600'),
        '/etc/sudoers.d/vm': ('vm ALL=(ALL) NOPASSWD: ALL\n', '0440'),
        '/usr/local/libexec/vm-vsock-ssh': (bridge, '0755'),
        '/etc/systemd/system/vm-vsock-ssh.service': ('''[Unit]
Description=VM management SSH over virtio-vsock
After=ssh.service
Wants=ssh.service
[Service]
ExecStartPre=/sbin/modprobe vmw_vsock_virtio_transport
ExecStart=/usr/bin/python3 /usr/local/libexec/vm-vsock-ssh
Restart=on-failure
[Install]
WantedBy=multi-user.target
''', '0644'),
    }
    if bf4:
        files['/var/lib/cloud/scripts/per-instance/20-vm-access'] = ("""#!/bin/bash
set -eu
id vm >/dev/null 2>&1 || useradd -m -s /bin/bash vm
chown -R vm:vm /home/vm/.ssh
chmod 0700 /home/vm/.ssh
systemctl daemon-reload
systemctl enable --now ssh.service vm-vsock-ssh.service
systemctl enable --now nico-local-ovs-sockets.service nico-local-disable-gro.timer
if ! command -v lldpd >/dev/null; then
    opts=(-o Dir::Etc::sourcelist=/etc/apt/sources.list.d/ubuntu.sources -o Dir::Etc::sourceparts=-)
    apt-get "${opts[@]}" update
    DEBIAN_FRONTEND=noninteractive apt-get "${opts[@]}" install -y --no-install-recommends lldpd
fi
systemctl enable --now lldpd
""", '0755')
        for path, (data, mode) in files.items():
            flavor['configFiles'].append(dict(operation='override', path=path, permissions=mode, raw=data))
        return flavor
    # Extend the supported post-install hook, retaining NICo/DPF's own setup.
    hook = '''
eval "$(declare -f bfb_custom_action1 | sed '1s/bfb_custom_action1/nico_stock_platform_action/')"
bfb_custom_action1() {
  nico_stock_platform_action || return
  chroot /mnt id vm >/dev/null 2>&1 || chroot /mnt useradd -m -s /bin/bash vm || return
  install -d -m 0700 /mnt/home/vm/.ssh || return
'''
    for path, (data, mode) in files.items():
        encoded = base64.b64encode(data.encode()).decode()
        hook += f"  mkdir -p /mnt{Path(path).parent} || return\n"
        hook += f"  printf '%s' '{encoded}' | base64 -d >/mnt{path} || return\n"
        hook += f"  chmod {mode} /mnt{path} || return\n"
    hook += '''  chroot /mnt chown -R vm:vm /home/vm/.ssh || return
  chroot /mnt ssh-keygen -A || return
  chroot /mnt systemctl enable ssh.service vm-vsock-ssh.service
}
'''
    flavor['bfcfgParameters'].append(hook)
    return flavor


def save_flavor(path, flavor):
    # Image inputs are uploaded by the SSH user. A root provisioner cannot
    # truncate those files in a protected /tmp directory. Atomic replacement
    # also preserves the original input if writing the new flavor fails.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent,
                                         prefix='.' + path.name + '.', delete=False) as output:
            temporary = Path(output.name)
            json.dump(flavor, output)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 4:
            raise ValueError('usage: authorize-flavor.py SPEC_JSON PUBLIC_KEY VSOCK_BRIDGE')
        spec, public_key, bridge = map(Path, sys.argv[1:])
        flavor = authorize(json.loads(spec.read_text()), public_key.read_text(), bridge.read_text())
        save_flavor(spec, flavor)
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f'Cannot authorize managed DPU access: {error}')
