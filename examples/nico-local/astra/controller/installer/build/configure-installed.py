#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Configure the installed simulation guest from its attached provisioning media."""
import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def read_seeds(paths):
    """Select vmctl's public key and DPF's independent cloud-init seed."""
    keys, dpf = [], []
    for path in paths:
        data = path / 'user-data'
        if not data.is_file():
            continue
        text = data.read_text()
        matches = re.findall(r'^\s+VM_SSH_AUTHORIZED_KEY=(.*)$', text, re.MULTILINE)
        for value in matches:
            words = shlex.split(value)
            if len(words) != 1 or not words[0].startswith(('ssh-ed25519 ', 'ssh-rsa ', 'ecdsa-')):
                raise ValueError('Invalid managed public SSH key in provisioning media')
            keys.append(words[0])
        if re.search(r'^\s*-?\s*path:\s*/opt/dpf/dpuagent.conf\s*$', text, re.MULTILINE):
            dpf.append(path)
    if len(keys) != 1 or len(dpf) != 1:
        raise ValueError(f'Expected one vmctl public key and one DPF seed; found {len(keys)} and {len(dpf)}')
    return keys[0], dpf[0]


def write(root, path, text, mode=0o644):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    target.chmod(mode)


def configure_files(root, key, seed, links):
    matches = [(n, f'02:00:00:{n:02x}:00:03') for n in (1, 2)
               if any(link.get('address') == f'02:00:00:{n:02x}:00:03' for link in links)]
    if len(matches) != 1:
        raise ValueError(f'Expected one ASTRA DPU OOB MAC, found {len(matches)}')
    node, mac = matches[0]
    grub = root / 'etc/default/grub'
    original = grub.read_text()
    if 'earlycon=pl011,0x01000000' not in original:
        raise ValueError('Pinned vendor GRUB configuration lacks expected physical UART argument')
    write(root, 'etc/default/grub.vmctl-vendor-original', original)
    grub.write_text(original.replace('earlycon=pl011,0x01000000', 'earlycon=pl011,0x09000000'))
    write(root, 'etc/systemd/network/10-vmctl-oob.link',
          f'[Match]\nMACAddress={mac}\n[Link]\nName=oob_net0\n')
    write(root, 'etc/netplan/95-vmctl-oob.yaml', f'''network:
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
''', 0o600)
    # Pin the installed seed: NoCloud otherwise lets external CIDATA override it.
    # Preserve DPF user-data byte for byte; never log its authentication data.
    dest = root / 'var/lib/cloud/seed/nocloud-net'
    dest.mkdir(parents=True, exist_ok=True)
    for name in ('user-data', 'meta-data', 'network-config'):
        source = seed / name
        if not source.is_file():
            raise ValueError(f'DPF seed missing {name}')
        shutil.copyfile(source, dest / name)
        (dest / name).chmod(0o600)
    write(root, 'etc/cloud/cloud.cfg.d/99-vmctl-dpf-seed.cfg', json.dumps({
        'datasource': {'NoCloud': {'fs_label': None,
            'seedfrom': 'file:///var/lib/cloud/seed/nocloud-net/'}}}) + '\n')
    write(root, 'home/vm/.ssh/authorized_keys', key + '\n', 0o600)
    (root / 'home/vm/.ssh').chmod(0o700)
    write(root, 'etc/sudoers.d/90-vmctl-guest', 'vm ALL=(ALL) NOPASSWD: ALL\n', 0o440)
    write(root, 'etc/systemd/system/vmctl-sshd-vsock.socket', '''[Unit]
Description=vmctl host-to-guest SSH management socket
[Socket]
ListenStream=vsock::22
Accept=yes
[Install]
WantedBy=sockets.target
''')
    write(root, 'etc/systemd/system/vmctl-sshd-vsock@.service', '''[Unit]
Description=vmctl host-to-guest SSH management connection
[Service]
ExecStart=/usr/sbin/sshd -i -o PasswordAuthentication=no -o KbdInteractiveAuthentication=no -o AllowUsers=vm -o AuthorizedKeysFile=/home/vm/.ssh/authorized_keys
StandardInput=socket
RuntimeDirectory=sshd
RuntimeDirectoryPreserve=yes
''')
    shutil.copyfile(HERE / 'vmctl-lab-hugepages.service', root / 'etc/systemd/system/vmctl-lab-hugepages.service')
    write(root, 'var/lib/vmctl-astra/installer.json', json.dumps({
        'version': 1, 'node': node, 'uart': '0x09000000', 'dpf_seed_preserved': True}) + '\n')


def configure(root, seeds, links):
    key, seed = read_seeds(seeds)
    def chroot(*args):
        subprocess.run(['chroot', str(root), *args], check=True)
    if subprocess.run(['chroot', str(root), 'id', 'vm'], stdout=subprocess.DEVNULL).returncode:
        chroot('useradd', '-m', '-s', '/bin/bash', 'vm')
    configure_files(root, key, seed, links)
    chroot('chown', '-R', 'vm:vm', '/home/vm/.ssh')
    chroot('visudo', '-cf', '/etc/sudoers.d/90-vmctl-guest')
    chroot('ssh-keygen', '-A')
    (root / 'run/sshd').mkdir(parents=True, exist_ok=True)
    chroot('/usr/sbin/sshd', '-t')
    chroot('netplan', 'generate')
    chroot('update-grub')
    chroot('systemctl', 'enable', 'vmctl-sshd-vsock.socket', 'vmctl-lab-hugepages.service')
    chroot('systemctl', 'mask', 'serial-getty@ttyAMA1.service', 'serial-getty@hvc0.service')
    subprocess.run(['sync'], check=True)
    print('ASTRA installed guest configured: virtual UART, OOB, DPF seed, vsock SSH, hugepages', flush=True)


def seed_devices():
    # The installer chroot has no udev database under /run. lsblk's LABEL
    # column can therefore be empty even for attached CIDATA filesystems.
    # Enumerate devices with lsblk, then probe their on-disk labels directly.
    block = json.loads(subprocess.check_output(['lsblk', '--json', '--paths', '--output', 'NAME']))
    def devices(items):
        for item in items:
            yield item['name']
            yield from devices(item.get('children', []))
    candidates = list(dict.fromkeys(devices(block['blockdevices'])))
    selected = []
    for device in candidates:
        result = subprocess.run(['blkid', '-p', '-s', 'LABEL', '-o', 'value', device],
                                text=True, capture_output=True)
        if result.returncode == 2:  # No matching label/filesystem signature.
            continue
        result.check_returncode()
        if result.stdout.strip().lower() == 'cidata':
            selected.append(device)
    if not selected:
        raise ValueError(f'No CIDATA filesystems found by direct probing of {candidates}')
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    args = parser.parse_args()
    # DPF supplies its seed as ISO9660. The installer kernel has not mounted
    # an ISO itself (GRUB loaded the initrd), and its minimal root lacks isofs.
    # We are in the installed OS chroot, whose matching modules are available.
    subprocess.run(['modprobe', 'isofs'], check=True)
    with tempfile.TemporaryDirectory(prefix='vmctl-astra-seeds-') as directory:
        mounted = []
        try:
            for index, device in enumerate(seed_devices()):
                path = Path(directory) / str(index)
                path.mkdir()
                subprocess.run(['mount', '-o', 'ro', device, str(path)], check=True)
                mounted.append(path)
            links = json.loads(subprocess.check_output(['ip', '-j', 'link']))
            configure(args.root, mounted, links)
        finally:
            for path in reversed(mounted):
                subprocess.run(['umount', str(path)], check=True)


if __name__ == '__main__':
    main()
