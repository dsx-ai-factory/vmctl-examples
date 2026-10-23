#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import base64
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import tarfile
import threading
import tomllib
import unittest
from unittest.mock import patch
import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace('-', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StockProfileTest(unittest.TestCase):
    def test_stock_topology_keeps_bmc_ownership_and_selects_stock_recipes(self):
        renderer = load(HERE.parent / 'render-stack.py')
        legacy = renderer.render(3, native_arm=True, stock_bfb=False)
        stock = renderer.render(3, native_arm=True, stock_bfb=True)
        # Preparation builds the selected control-plane recipe explicitly;
        # stack build must consume its tag, without selecting another recipe.
        self.assertIsInstance(stock['vms']['nico-local-dpf-nico']['image'], str)
        for n in range(1, 4):
            prefix = f'nico-local-dpf-'
            bmc = stock['vms'][f'{prefix}dpu-bmc-{n}']
            dpu = stock['vms'][f'{prefix}dpu-{n}']
            self.assertEqual(bmc['power_target'], f'{prefix}dpu-{n}')
            self.assertEqual(bmc['devices']['rshim']['source'], dpu['devices']['rshim']['source'])
            self.assertEqual(bmc['devices']['rshim']['port'], 'host')
            self.assertEqual(dpu['devices']['rshim']['port'], 'chip')
            self.assertTrue(bmc['image']['build']['path'].endswith('/output/bmc-rshim/build'))
            self.assertNotIn('rshim', stock['vms'][f'{prefix}host-{n}']['devices'])
            self.assertEqual({k: v for k, v in dpu['devices'].items() if k != 'rshim'},
                             legacy['vms'][f'{prefix}dpu-{n}']['devices'])
        with self.assertRaisesRegex(ValueError, 'ARM64'):
            renderer.render(3, native_arm=False, stock_bfb=True)

    def test_staged_recipes_preserve_inputs_and_remove_custom_installer(self):
        module = load(HERE / 'prepare-contexts.py')
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            example = repo / 'examples/nico-local'
            shutil.copytree(HERE.parent / 'bmc/build', example / 'bmc/build', ignore=shutil.ignore_patterns('output', 'inputs'))
            shutil.copytree(HERE, example / 'rshim', ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(REPO / 'examples/rshim', repo / 'examples/rshim', ignore=shutil.ignore_patterns('__pycache__'))
            module.prepare(repo, REPO / 'library/nico/lab-arm64/build')
            bmc = example / 'output/bmc-rshim/build'
            recipe = (bmc / 'Image.pkr.hcl').read_text()
            self.assertNotIn('source = "installer"', recipe)
            self.assertNotIn('sudo install -m 0644 /tmp/dpu-installer-template.img', recipe)
            self.assertIn('sudo rm -rf /tmp/go-source', recipe)
            lab = example / 'output/control-plane-rshim/build'
            self.assertEqual((lab / 'publish-dpu-image.sh').read_bytes(), (HERE / 'publish-stock-bfb.py').read_bytes())
            recipe = (lab / 'Image.pkr.hcl').read_text()
            self.assertIn('content = var.vm_ssh_authorized_key', recipe)
            self.assertLess(recipe.index('sudo python3 /tmp/rshim-access/authorize-flavor.py'), recipe.index('bash /tmp/rshim-provision.sh'))
            self.assertTrue((lab / 'rshim-access/vsock-ssh.py').is_file())

    def test_vendor_bfb_is_published_byte_for_byte_and_failures_preserve_metadata(self):
        module = load(HERE / 'publish-stock-bfb.py')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bfb = root / 'vendor.bfb'
            payload = b'UNCHANGED vendor boot stream\x00\xff\n'
            bfb.write_bytes(payload)
            checksum = hashlib.sha256(payload).hexdigest()
            pin = {'sha256': checksum}
            metadata = root / 'metadata'
            def append(command, **kwargs):
                layer = Path(command[command.index('--layer-dir') + 1])
                artifact = layer / f'dpu-image/layers/{checksum}/disk.bfb'
                self.assertEqual(artifact.read_bytes(), payload)
                self.assertEqual((layer / 'dpu-image/top-hash').read_text().strip(), 'sha256:' + checksum)
                self.assertEqual((layer / 'dpu-image/layer-sha256').read_text().strip(), checksum)
                self.assertFalse(list(layer.rglob('disk.qcow2')))
            with patch.dict(os.environ, NICO_LOCAL_INSTALL_IMAGE_METADATA_ROOT=str(metadata)):
                with patch.object(module.subprocess, 'run', side_effect=append):
                    module.publish(bfb, pin=pin)
                self.assertEqual((metadata / 'dpu/layer-sha256').read_text().strip(), checksum)
                (metadata / 'dpu/top-hash').write_text('previous-selection')
                with patch.object(module.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'append')):
                    with self.assertRaises(subprocess.CalledProcessError):
                        module.publish(bfb, pin=pin)
                self.assertEqual((metadata / 'dpu/top-hash').read_text(), 'previous-selection')
                with patch.object(module.subprocess, 'run') as append_mock:
                    with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                        module.publish(bfb, pin={'sha256': '0' * 64})
                    append_mock.assert_not_called()

    def test_host_payload_keeps_its_artifact_metadata_and_original_bytes(self):
        module = load(HERE / 'publish-stock-bfb.py')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bfb = root / 'vendor.bfb'
            bfb.write_bytes(b'vendor BFB fixture')
            payload = b'host image fixture'
            host_digest = hashlib.sha256(payload).hexdigest()
            top = 'sha256:' + 'a' * 64
            host = root / 'host.vmi'
            with tarfile.open(host, 'w:gz') as archive:
                for name, content in {
                    'manifest.json': json.dumps({'topHash': top}).encode(),
                    f'layers/{top[7:]}/disk.qcow2': payload,
                }.items():
                    entry = tarfile.TarInfo(name)
                    entry.size = len(content)
                    archive.addfile(entry, io.BytesIO(content))
            def append(command, **kwargs):
                layer = Path(command[command.index('--layer-dir') + 1]) / 'host-image'
                self.assertEqual((layer / 'top-hash').read_text().strip(), top)
                self.assertEqual((layer / 'layer-sha256').read_text().strip(), host_digest)
                self.assertEqual((layer / f'layers/{top[7:]}/disk.qcow2').read_bytes(), payload)
                self.assertIn('io.vm.nico-local.host-image-sha256=' + host_digest, command)
            with patch.dict(os.environ, NICO_LOCAL_INSTALL_IMAGE_METADATA_ROOT=str(root / 'metadata')):
                with patch.object(module.subprocess, 'run', side_effect=append):
                    module.publish(bfb, host, pin={'sha256': module.digest(bfb)})
            self.assertEqual((root / 'metadata/host/top-hash').read_text().strip(), top)

    def test_flavor_retains_nico_native_dataplane_and_virtualizes_only_platform(self):
        flavor = load(HERE / 'prepare-flavor.py').prepare(REPO)
        self.assertEqual(flavor['dpuMode'], 'zero-trust')
        self.assertIn('default_hugepagesz=2M', flavor['grub']['kernelParameters'])
        self.assertIn('WITH_NIC_FW_UPDATE=no', flavor['bfcfgParameters'])
        self.assertIn('device=/dev/vda', flavor['bfcfgParameters'])
        self.assertIn('OVS_DOCA="yes"', next(f['raw'] for f in flavor['configFiles'] if f['path'] == '/etc/mellanox/mlnx-ovs.conf'))
        original = copy.deepcopy(flavor)
        key = 'ssh-ed25519 ' + base64.b64encode(b'public-key-fixture').decode()
        result = load(HERE / 'authorize-flavor.py').authorize(flavor, key, (HERE / 'vsock-ssh.py').read_text())
        self.assertEqual(result['configFiles'], original['configFiles'])
        self.assertEqual(result['bfcfgParameters'][:-1], original['bfcfgParameters'])
        with tempfile.NamedTemporaryFile(mode='w') as script:
            script.write('\n'.join(result['bfcfgParameters']))
            script.flush()
            subprocess.run(['bash', '-n', script.name], check=True)

    def test_ssh_transport_preserves_data_and_half_close(self):
        module = load(HERE / 'vsock-ssh.py')
        a, b = socket.socketpair()
        c, d = socket.socketpair()
        with a, b, c, d:
            a.settimeout(3)
            d.settimeout(3)
            thread = threading.Thread(target=module.relay, args=(b, c), daemon=True)
            thread.start()
            a.sendall(b'SSH request')
            a.shutdown(socket.SHUT_WR)
            self.assertEqual(d.recv(1024), b'SSH request')
            self.assertEqual(d.recv(1024), b'')
            d.sendall(b'SSH response')
            d.shutdown(socket.SHUT_WR)
            self.assertEqual(a.recv(1024), b'SSH response')
            self.assertEqual(a.recv(1024), b'')
            thread.join(3)
            self.assertFalse(thread.is_alive())

    def test_flavor_write_is_atomic_and_private(self):
        module = load(HERE / 'authorize-flavor.py')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            spec = root / 'flavor.json'
            spec.write_text('{"previous":true}\n')
            spec.chmod(0o644)
            updated = {'bfcfgParameters': ['public-key-hook']}
            with patch.object(module.os, 'replace', side_effect=OSError('publication failed')):
                with self.assertRaisesRegex(OSError, 'publication failed'):
                    module.save_flavor(spec, updated)
            self.assertEqual(spec.read_text(), '{"previous":true}\n')
            self.assertEqual(list(root.iterdir()), [spec])
            module.save_flavor(spec, updated)
            self.assertEqual(json.loads(spec.read_text()), updated)
            self.assertEqual(spec.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(root.iterdir()), [spec])

    def test_stock_os_has_bootstrap_routes_and_local_registry(self):
        flavor = load(HERE / 'prepare-flavor.py').prepare(REPO)
        files = {f['path']: f['raw'] for f in flavor['configFiles']}
        network = yaml.safe_load(files['/etc/netplan/40-vmctl-platform.yaml'])['network']['ethernets']
        by_mac = {nic['match']['macaddress']: nic for nic in network.values()}
        topology = load(HERE.parent / 'render-stack.py').render(7, native_arm=True, stock_bfb=True)
        for n in range(1, 8):
            dpu = topology['vms'][f'nico-local-dpf-dpu-{n}']
            admin = by_mac[dpu['nics'][0]['mac']]
            self.assertEqual(admin['set-name'], 'oob_net0')
            self.assertFalse(admin['dhcp4-overrides']['use-routes'])
            routes = {route['to']: route for route in admin['routes']}
            self.assertEqual(routes['192.168.49.0/24']['via'], '192.168.50.1')
            self.assertEqual(routes['192.168.51.0/24']['via'], '192.168.50.250')
            self.assertEqual(routes['10.96.0.0/12']['scope'], 'link')
            for nic, name in zip(dpu['nics'][1:4], ('p0virt', 'p1virt', 'host0')):
                config = by_mac[nic['mac']]
                self.assertEqual(config['set-name'], name)
                self.assertFalse(config['dhcp4'])
                self.assertEqual(config['link-local'], [])
            registry = dpu['env']['NICO_DPF_REGISTRY']['value']
            hosts = tomllib.loads(files[f'/etc/containerd/certs.d/{registry}/hosts.toml'])
            self.assertEqual(hosts['server'], f'http://{registry}')
            self.assertEqual(hosts['host'][hosts['server']]['capabilities'], ['pull', 'resolve'])
        self.assertNotIn('registryEndpoint', flavor.get('containerdConfig', {}))


if __name__ == '__main__':
    unittest.main()
