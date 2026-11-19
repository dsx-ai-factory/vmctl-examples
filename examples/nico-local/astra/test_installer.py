#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import gzip
import json
import importlib.util
from pathlib import Path
import tempfile
import subprocess
import shutil
import os
import unittest
import sys
from unittest.mock import patch

BUILD = Path(__file__).resolve().parent / 'controller/installer/build'

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, BUILD / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

installer = load('astra_installer', 'build-installer.py')
guest = load('astra_installed_guest', 'configure-installed.py')

class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.vm = self.root / 'vm-seed'
        self.dpf = self.root / 'dpf-seed'
        self.vm.mkdir(); self.dpf.mkdir()
        self.key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestFixture vmctl-test'
        (self.vm / 'user-data').write_text("#cloud-config\nwrite_files:\n  - path: /etc/vm/environment\n    content: |\n      VM_SSH_AUTHORIZED_KEY='" + self.key + "'\n")
        (self.dpf / 'user-data').write_text('#cloud-config\nwrite_files:\n  - path: /opt/dpf/dpuagent.conf\n    content: |\n      --dpu-name=test\n')
        (self.dpf / 'meta-data').write_text('instance-id: dpf-test\n')
        (self.dpf / 'network-config').write_text('network: {config: disabled}\n')

    def test_overlay_is_deterministic_and_extracts_as_separate_initramfs_member(self):
        files = {'etc/bf.cfg': b'example-hook', 'opt/vmctl-astra/test.py': b'test-script'}
        result = installer.overlay(files)
        self.assertEqual(result, installer.overlay(dict(reversed(list(files.items())))))
        # Concatenating must preserve both the vendor member and new entries.
        raw = gzip.decompress(gzip.compress(b'vendor', mtime=0) + result)
        self.assertTrue(raw.startswith(b'vendor070701'))
        data = raw[len(b'vendor'):]; offset = 0; found = {}
        while offset < len(data):
            header = data[offset:offset+110]
            self.assertEqual(header[:6], b'070701')
            fields = [int(header[i:i+8], 16) for i in range(6, 110, 8)]
            offset += 110
            name = data[offset:offset+fields[11]-1].decode()
            offset = (offset+fields[11]+3)//4*4
            payload = data[offset:offset+fields[6]]
            offset = (offset+fields[6]+3)//4*4
            if name == 'TRAILER!!!': break
            found[name] = payload
        for name, value in files.items(): self.assertEqual(found[name], value)

    def test_hook_uses_installed_python_when_initramfs_python_is_incomplete(self):
        target = self.root / 'target'
        payload = self.root / 'payload'
        target.mkdir(); payload.mkdir()
        for name in ('configure-installed.py', 'vmctl-lab-hugepages.service'):
            shutil.copy2(BUILD/name, payload/name)
        bindir = self.root / 'hook-bin'
        bindir.mkdir()
        broken = bindir/'python3'
        broken.write_text('#!/bin/sh\necho "ModuleNotFoundError: json" >&2\nexit 99\n')
        broken.chmod(0o755)
        record = self.root/'chroot-arguments'
        chroot = bindir/'chroot'
        chroot.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CHROOT_RECORD"\nexit 0\n')
        chroot.chmod(0o755)
        env = {**os.environ, 'PATH': str(bindir)+':'+os.environ['PATH'], 'CHROOT_RECORD': str(record)}
        # Reproduce the minimal initramfs limitation before exercising the hook.
        self.assertEqual(subprocess.run(['python3', '-c', 'import json'], env=env, capture_output=True).returncode, 99)
        hook = (BUILD/'bf.cfg').read_text().replace('/opt/vmctl-astra', str(payload)).replace('/mnt', str(target))
        script = self.root/'hook.sh'
        script.write_text(hook+'\nlog(){ :; }\nbfb_modify_os\n')
        subprocess.run(['bash', str(script)], check=True, env=env, capture_output=True)
        args = record.read_text().splitlines()
        self.assertEqual(args[0:2], [str(target), '/usr/bin/env'])
        self.assertIn('/usr/bin/python3', args)
        self.assertEqual(args[-2:], ['--root', '/'])
        self.assertTrue((target/'usr/local/lib/vmctl-astra/configure-installed.py').is_file())

    def test_staged_exports_name_files_and_match_actual_payload(self):
        controller = BUILD.parents[1]
        spec = importlib.util.spec_from_file_location('astra_prepare_final', controller/'prepare-lab.py')
        stage = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stage)
        final = self.root/'final/build'
        (final/'inputs').mkdir(parents=True)
        shutil.copy2(controller/'Image.pkr.hcl', final/'Image.pkr.hcl')
        stage.stage_installer(final)
        text = (final/'Image.pkr.hcl').read_text()
        self.assertNotIn('@@ASTRA_INSTALLER@@', text)
        source = final/'inputs/installer'
        files = {'etc/bf.cfg': (source/'bf.cfg').read_bytes(),
                 'opt/vmctl-astra/configure-installed.py': (source/'configure-installed.py').read_bytes(),
                 'opt/vmctl-astra/vmctl-lab-hugepages.service': (source/'vmctl-lab-hugepages.service').read_bytes()}
        name = installer.derived_name(files, (source/'build-installer.py').read_bytes())
        self.assertIn('source = "/usr/share/nico-astra/media/'+name+'"', text)
        self.assertIn('destination = "output/installer-media/'+name+'"', text)
        self.assertIn('destination = "output/installer-media/'+name+'.provenance.json"', text)
        self.assertTrue((final/'output/installer-media').is_dir())

    def test_media_url_identity_tracks_every_customization_input(self):
        files = {'etc/bf.cfg': b'hook', 'opt/vmctl-astra/configure-installed.py': b'configure'}
        first = installer.derived_name(files, b'builder')
        self.assertEqual(first, installer.derived_name(dict(reversed(list(files.items()))), b'builder'))
        self.assertNotEqual(first, installer.derived_name(files, b'new builder'))
        changed = {**files, 'etc/bf.cfg': b'new hook'}
        self.assertNotEqual(first, installer.derived_name(changed, b'builder'))

    def test_distinguishes_management_seed_and_dpf_seed(self):
        key, seed = guest.read_seeds([self.dpf, self.vm])
        self.assertEqual(key, self.key)
        self.assertEqual(seed, self.dpf)

    def test_seed_discovery_probes_filesystems_without_udev_labels(self):
        blocks = {'blockdevices': [
            {'name': '/dev/vda', 'label': None},
            {'name': '/dev/vdb', 'label': None},
            {'name': '/dev/sr1', 'label': None}]}
        def probe(args, **kwargs):
            device = args[-1]
            label = {'/dev/vdb': 'CIDATA\n', '/dev/sr1': 'cidata\n'}.get(device, '')
            return subprocess.CompletedProcess(args, 0 if label else 2, label, '')
        with patch.object(guest.subprocess, 'check_output', return_value=json.dumps(blocks).encode()), \
                patch.object(guest.subprocess, 'run', side_effect=probe):
            self.assertEqual(guest.seed_devices(), ['/dev/vdb', '/dev/sr1'])

    def test_seed_probe_io_failure_is_not_treated_as_missing_seed(self):
        blocks = {'blockdevices': [{'name': '/dev/vdb'}]}
        failure = subprocess.CompletedProcess(['blkid'], 4, '', 'read failed')
        with patch.object(guest.subprocess, 'check_output', return_value=json.dumps(blocks).encode()), \
                patch.object(guest.subprocess, 'run', return_value=failure), \
                self.assertRaises(subprocess.CalledProcessError):
            guest.seed_devices()

    def test_installer_loads_iso9660_before_mounting_dpf_seed(self):
        loaded = False
        mounts = []
        def run(args, **kwargs):
            nonlocal loaded
            if args == ['modprobe', 'isofs']:
                loaded = True
            elif args[0] == 'mount':
                if not loaded:
                    raise subprocess.CalledProcessError(32, args, stderr='unknown filesystem type iso9660')
                mounts.append(args[-2])
            return subprocess.CompletedProcess(args, 0)
        with patch.object(sys, 'argv', ['configure-installed.py', '--root', '/']), \
                patch.object(guest, 'seed_devices', return_value=['/dev/vdb', '/dev/vdc']), \
                patch.object(guest, 'configure') as configure, \
                patch.object(guest.subprocess, 'check_output', return_value=b'[]'), \
                patch.object(guest.subprocess, 'run', side_effect=run):
            guest.main()
        self.assertEqual(mounts, ['/dev/vdb', '/dev/vdc'])
        configure.assert_called_once()

    def test_missing_or_ambiguous_seeds_are_rejected(self):
        for paths in ([self.vm], [self.dpf], [self.vm, self.vm, self.dpf], [self.vm, self.dpf, self.dpf]):
            with self.subTest(paths=paths), self.assertRaises(ValueError): guest.read_seeds(paths)

    def test_shell_content_is_not_executed_as_a_public_key(self):
        (self.vm/'user-data').write_text('      VM_SSH_AUTHORIZED_KEY=$(touch /tmp/unsafe)\n')
        with self.assertRaises(ValueError): guest.read_seeds([self.vm, self.dpf])

    def test_installed_guest_has_correct_uart_and_independent_dpf_seed(self):
        for node in (1, 2):
            root = self.root / str(node)
            (root/'etc/default').mkdir(parents=True)
            old = 'GRUB_CMDLINE_LINUX="console=ttyAMA0 earlycon=pl011,0x01000000 modprobe.blacklist=mlx5_core,mlx5_ib"\n'
            (root/'etc/default/grub').write_text(old)
            guest.configure_files(root, self.key, self.dpf, [{'address': f'02:00:00:{node:02x}:00:03'}])
            self.assertIn('earlycon=pl011,0x09000000', (root/'etc/default/grub').read_text())
            self.assertEqual(old, (root/'etc/default/grub.vmctl-vendor-original').read_text())
            for name in ('user-data', 'meta-data', 'network-config'):
                self.assertEqual((self.dpf/name).read_bytes(), (root/'var/lib/cloud/seed/nocloud-net'/name).read_bytes())
            config = json.loads((root/'etc/cloud/cloud.cfg.d/99-vmctl-dpf-seed.cfg').read_text())
            self.assertIsNone(config['datasource']['NoCloud']['fs_label'])
            self.assertEqual(config['datasource']['NoCloud']['seedfrom'], 'file:///var/lib/cloud/seed/nocloud-net/')
            self.assertEqual(self.key+'\n', (root/'home/vm/.ssh/authorized_keys').read_text())
            self.assertEqual(0o600, (root/'home/vm/.ssh/authorized_keys').stat().st_mode & 0o777)
            self.assertIn(f'02:00:00:{node:02x}:00:03', (root/'etc/systemd/network/10-vmctl-oob.link').read_text())

    def test_fresh_enrollment_stops_dpus_before_factory_activation(self):
        example = self.root / 'example'
        astra = example / 'astra'
        astra.mkdir(parents=True)
        source = BUILD.parents[2] / 'enroll-fresh.sh'
        shutil.copy2(source, astra / 'enroll-fresh.sh')
        for name in ('nvlink-enroll.sh', 'nico-admin.sh'):
            (example / name).write_text('#!/bin/sh\nexit 0\n')
        bindir = self.root / 'bin'
        bindir.mkdir()
        log = self.root / 'commands'
        for name in ('vm', 'python3'):
            executable = bindir / name
            executable.write_text('#!/bin/sh\nprintf "%s\\n" "' + name + ' $*" >> "$COMMAND_LOG"\n')
            executable.chmod(0o755)
        subprocess.run(['bash', str(astra/'enroll-fresh.sh')], check=True,
                       env={**os.environ, 'PATH': str(bindir)+':'+os.environ['PATH'], 'COMMAND_LOG': str(log)})
        commands = log.read_text().splitlines()
        self.assertEqual(commands[:2], ['vm kill nico-local-dpf-dpu-1', 'vm kill nico-local-dpf-dpu-2'])
        self.assertIn('initialize-firmware.py', commands[2])
        self.assertEqual(commands[3:5], ['vm start nico-local-dpf-dpu-1', 'vm start nico-local-dpf-dpu-2'])
        self.assertEqual(commands[-4:], [
            f'vm shell nico-local-dpf-{role}-{node} -- sudo networkctl renew ens3f0'
            for role in ('host-bmc', 'dpu-bmc') for node in (1, 2)])

    def test_unknown_board_is_rejected_before_modifying_installed_files(self):
        with self.assertRaises(ValueError): guest.configure_files(self.root/'target', self.key, self.dpf, [])
        self.assertFalse((self.root/'target').exists())

if __name__ == '__main__': unittest.main()
