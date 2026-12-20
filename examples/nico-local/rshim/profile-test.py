#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import base64
import copy
import fnmatch
import hashlib
import gzip
import importlib.util
import io
import json
import os
from pathlib import Path
import re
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
    def test_mixed_boards(self):
        render = load(HERE.parent / 'render-stack.py').render
        with patch.dict(os.environ, NICO_LOCAL_HARDWARE='bf3'):
            original = render(3)
        with patch.dict(os.environ, NICO_LOCAL_HARDWARE='mixed'):
            with self.assertRaises(ValueError):
                render(1)
            stack = render(3)
            flavor = load(HERE / 'prepare-flavor.py').prepare(REPO, bf4=True)
        self.assertEqual(len(stack['vms']), 14)
        for group in ('devices', 'vms'):
            for name, value in original[group].items():
                if name.endswith(('-2', '-3')):
                    self.assertEqual(stack[group][name], value)
        bmc = stack['vms']['nico-local-dpf-dpu-bmc-1']
        self.assertNotIn('rshim', bmc['devices'])
        self.assertNotIn('NICO_LOCAL_BFB_MODE', bmc['env'])
        device = stack['devices']['mlx5nic-1']
        self.assertTrue(device['build'].endswith('/bf4/cmd/bf4'))
        self.assertEqual(device['parameters']['firmware_psid'], bmc['env']['NICO_LOCAL_BF4_PSID']['value'])
        self.assertIn('PF_SF_BAR_SIZE=14', flavor['nvconfig'][0]['parameters'])
        self.assertEqual(flavor['dpuMode'], 'zero-trust')
        ovs = next(f['raw'] for f in flavor['configFiles'] if f['path'].endswith('/nico-local-native-ovs'))
        self.assertIn('flow-limit=128', ovs)
        self.assertNotRegex(ovs, r'flow-limit=1\b')
        self.assertFalse(any('rshim' in f['path'] for f in flavor['configFiles']))

    def test_hbn_rotation_in_both_installers(self):
        prepare = load(HERE / 'prepare-flavor.py').prepare
        files = {f['path']: f['raw'] for f in prepare(REPO, bf4=True)['configFiles']}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.install_platform(prepare(REPO), root)
            self.assertEqual(result.returncode, 0, result.stderr)
            for path in ('/usr/local/libexec/nico-local-hbn-logrotate',
                         '/etc/systemd/system/nico-local-hbn-logrotate.service',
                         '/etc/systemd/system/nico-local-hbn-logrotate.timer',
                         '/etc/systemd/system/kubelet.service.d/20-nico-local.conf'):
                self.assertEqual((root / path[1:]).read_text(), files[path])
        self.assertIn('Wants=nico-local-hbn-logrotate.timer',
                      files['/etc/systemd/system/kubelet.service.d/20-nico-local.conf'])

    def test_bf4_hbn_policy_before_agent_start(self):
        spec = load(HERE / 'prepare-flavor.py').prepare(REPO, bf4=True)
        files = {entry['path']: entry['raw'] for entry in spec['configFiles']}
        helper = '/usr/local/libexec/nico-local-configure-hbn-apparmor'
        switch = '/usr/local/libexec/nico-local-bf4-switch'
        unit = files['/etc/systemd/system/dpu-agent.service.d/10-virtual-board.conf']
        self.assertIn('ExecStartPre=' + switch, unit)
        self.assertIn('rotate_now rix,', files[helper])
        script = files[switch]
        self.assertIn(helper, script)
        self.assertIn('usr.sbin.rsyslogd', script)
        self.assertLess(script.index(helper), script.index('apparmor_parser -r'))
        self.assertLess(script.index('apparmor_parser -r'), script.index('devlink dev'))

    def test_mixed_site_preserves_bf3(self):
        module = load(HERE.parent / 'configure-bf4.py')
        source = '[dpf.deployments.bf3]\nflavor_name = "old"\n'
        args = ('new', 'https://media/os.iso', 'https://media/fw.fwpkg')
        result = module.configure(source, *args)
        self.assertEqual(result, module.configure(result, *args))
        deployments = tomllib.loads(result)['dpf']['deployments']
        self.assertEqual(deployments['bf3']['flavor_name'], 'old')
        software = deployments['bf4_generic']['bluefield_software']
        self.assertEqual(software['pldm_fw_bundle'][module.PSID], args[2])
        with self.assertRaises(ValueError):
            module.configure(result, 'changed', *args[1:])

    def test_bmc_time_site_config_is_root_scoped_and_idempotent(self):
        module = load(HERE / 'configure-bmc-time.py')
        for source in ('sitename = "lab"\n[section]\nvalue = 1\n',
                       'ntp_servers = []\n[section]\nvalue = 1\n'):
            result = module.update_site_config('site.toml', source)
            self.assertEqual(tomllib.loads(result)['ntp_servers'], ['192.168.50.253'])
            self.assertEqual(module.update_site_config('site.toml', result), result)
        with self.assertRaisesRegex(ValueError, 'different NTP servers'):
            module.update_site_config('site.toml', 'ntp_servers = ["192.0.2.1"]\n')

    def test_flavor_rejects_inconsistent_registry_settings(self):
        module = load(HERE / 'prepare-flavor.py')
        renderer = load(HERE.parent / 'render-stack.py')
        topology = renderer.render(7)
        topology['vms']['nico-local-dpf-dpu-1']['env']['NICO_DPF_REGISTRY']['value'] = 'different:5000'
        original_load = module.load

        def substituted_load(path):
            return renderer if path.name == 'render-stack.py' else original_load(path)

        with patch.object(renderer, 'render', return_value=topology), patch.object(module, 'load', side_effect=substituted_load):
            with self.assertRaisesRegex(ValueError, 'same registry'):
                module.prepare(REPO)

    def test_verifier_resolves_topology_without_caller_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            example = root / 'nico'
            profile = example / 'rshim'
            profile.mkdir(parents=True)
            shutil.copy2(HERE / 'verify.sh', profile / 'verify.sh')
            shutil.copy2(HERE.parent / 'topology.sh', example / 'topology.sh')
            (example / 'output').mkdir()
            (example / 'output/stack.yaml').write_text('vms:\n' + ''.join(
                f'  nico-local-dpf-host-{n}:\n' for n in range(1, 4)))
            fake_vm = root / 'vm'
            (root / 'rshim').mkdir()
            (root / 'rshim/stock-bfb.json').write_text(json.dumps({'sha256': 'a' * 64}))
            fake_vm.write_text("""#!/bin/sh
if [ "$2" = nico-local-dpf-nico ]; then
    echo "sha256:$DIGEST"
    echo "$DIGEST"
    exit 0
fi
echo "$*"
if [ "$2" = nico-local-dpf-dpu-bmc-1 ]; then exit 0; fi
exit 42
""")
            fake_vm.chmod(0o755)
            env = {k: v for k, v in os.environ.items()
                   if k not in ('example_dir', 'NICO_LOCAL_HOST_COUNT')}
            def verify(digest):
                return subprocess.run(['bash', str(profile / 'verify.sh')], cwd=root,
                                      env={**env, 'VM_BIN': str(fake_vm), 'DIGEST': digest},
                                      text=True, capture_output=True)
            stale = verify('b' * 64)
            self.assertEqual(stale.returncode, 1)
            self.assertIn('does not match', stale.stderr)
            result = verify('a' * 64)
            # Reach the managed guest operation and propagate its deliberate
            # failure, instead of failing on a missing caller shell variable.
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertIn('shell nico-local-dpf-dpu-bmc-1 -- sudo python3 -', result.stdout)
            self.assertIn('shell nico-local-dpf-dpu-1 -- sudo bash -se', result.stdout)

    def run_platform_hook(self, hook, root):
        # Execute the actual early-install payload, substituting only chroot
        # so this host-safe test can inspect the installed files and modes.
        tools = root / 'tools'
        tools.mkdir()
        chroot = tools / 'chroot'
        chroot.write_text('''#!/bin/sh
test "$1" = "$TEST_ROOT" || exit 1
shift
if [ "$1" = /usr/bin/gzip ]; then
  shift
  exec "$TEST_INSTALLED_GZIP" "$@"
fi
test "$1 $2 $3" = 'systemctl enable rshim-platform-network.service'
''')
        chroot.chmod(0o755)
        # The stock BFB initramfs has no gzip executable. Decompression must
        # use the gzip from the installed Ubuntu root, after OS extraction.
        gzip = tools / 'gzip'
        gzip.write_text('#!/bin/sh\necho "gzip unavailable in installer" >&2\nexit 127\n')
        gzip.chmod(0o755)
        return subprocess.run(['bash', '-ec', hook + '\nrshim_install_platform "$TEST_ROOT"\n'],
                              env={**os.environ, 'TEST_ROOT': str(root),
                                   'TEST_INSTALLED_GZIP': shutil.which('gzip'),
                                   'PATH': str(tools) + os.pathsep + os.environ['PATH']},
                              text=True, capture_output=True)

    def install_platform(self, flavor, root):
        hook = next(p for p in flavor['bfcfgParameters']
                    if p.startswith('rshim_install_platform()'))
        return self.run_platform_hook(hook, root)

    def test_stock_topology_keeps_bmc_ownership_and_selects_stock_recipes(self):
        renderer = load(HERE.parent / 'render-stack.py')
        stock = renderer.render(3)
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
            self.assertNotIn('board', bmc)
            self.assertEqual(bmc['machine_type'], 'virt,iommu=smmuv3')
            self.assertEqual(bmc['devices']['rshim']['pci_address'], '0000:08:00.0')
            self.assertFalse(any(k.startswith(('bluefield-fru-', 'nico-mctp-')) for k in stock['devices']))
            self.assertNotIn('machine_type', stock['vms'][f'{prefix}host-bmc-{n}'])
            self.assertEqual(dpu['devices']['rshim']['port'], 'chip')
            self.assertTrue(bmc['image']['build']['path'].endswith('/output/bmc-rshim/build'))
            self.assertNotIn('rshim', stock['vms'][f'{prefix}host-{n}']['devices'])
            self.assertIn('board_power', dpu['devices'])

    def test_staged_recipes_preserve_inputs_and_remove_custom_installer(self):
        module = load(HERE / 'prepare-contexts.py')
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            example = repo / 'examples/nico-local'
            shutil.copytree(HERE.parent / 'bmc/build', example / 'bmc/build', ignore=shutil.ignore_patterns('output', 'inputs'))
            shutil.copytree(HERE, example / 'rshim', ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(REPO / 'examples/rshim', repo / 'examples/rshim', ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(REPO / 'devices/rshim/guest', repo / 'devices/rshim/guest', dirs_exist_ok=True)
            module.prepare(repo, REPO / 'library/nico/lab-arm64/build')
            bmc = example / 'output/bmc-rshim/build'
            finalize = (example / 'output/control-plane-rshim/build/finalize.sh').read_text()
            self.assertIn('"livenessProbe":{"timeoutSeconds":5}', finalize)
            self.assertIn('"readinessProbe":{"timeoutSeconds":5}', finalize)
            self.assertIn('"requests":{"cpu":"1","memory":"512Mi"}', finalize)
            self.assertIn('"limits":{"cpu":"2","memory":"1Gi"}', finalize)
            self.assertIn('rollout status statefulset/postgres', finalize)
            host_os = (example / 'output/control-plane-rshim/build/configure-host-os.sh').read_text()
            self.assertIn('if [[ "$method" = POST && "$path" = /operating-system ]]; then request_timeout=120; fi', host_os)
            self.assertIn('--max-time "$request_timeout"', host_os)
            self.assertIn('Do not replay timeouts or ambiguous mutation failures', host_os)
            endpoints = (example / 'output/control-plane-rshim/build/configure-dpf-endpoints.sh').read_text()
            self.assertIn('bfb_registry_address="https://192.168.50.250:$bfb_registry_node_port"', endpoints)
            self.assertIn('osInstallTimeout:"3h"', endpoints)
            registry = yaml.safe_load((example / 'output/control-plane-rshim/build/k8s/dpf-bfb-registry-service.yaml').read_text())
            self.assertEqual(registry['spec']['ports'][0]['targetPort'], 8443)
            attach = (example / 'output/control-plane-rshim/build/attach-nico.sh').read_text()
            self.assertLess(attach.index('k8s/networks.yaml'), attach.index('rshim/configure-bmc-time.py'))
            site_agent = (example / 'output/control-plane-rshim/build/start-site-agent.sh').read_text()
            self.assertIn('rollout status statefulset/nico-rest-site-agent -n nico-rest --timeout=900s', site_agent)
            pxe = (example / 'output/control-plane-rshim/build/build-pxe-artifacts.sh').read_text()
            patch = json.loads((example / 'output/control-plane-rshim/build/k8s/pxe-dpf-patch.json').read_text())
            containers = patch['spec']['template']['spec']['initContainers']
            init, = (c for c in containers if c['name'] == 'nico-local-pxe-artifacts')
            shell, flag, script = init['command']
            self.assertNotIn('dpu-qcow-imager.efi', script)
            # Run the staged init checks with only the stock ARM64 payload.
            for path in ('/forge-boot-artifacts', '/tftp', '/aarch64', '/dpu-image', '/host-image'):
                script = re.sub(r'(?<=[ ="])' + path + r'(?=[/ ;])', str(repo) + path, script)
            # Redirect absolute paths only, leaving shell variable suffixes intact.
            assets = repo / 'aarch64'
            assets.mkdir()
            for name in ('qcow-imager.efi', 'ipxe.efi', 'scout.efi', 'scout.squashfs'):
                (assets / name).write_text(name)
            dpu = repo / 'dpu-image'
            digest = 'a' * 64
            layer = dpu / 'layers' / digest
            layer.mkdir(parents=True)
            (dpu / 'top-hash').write_text('sha256:' + digest)
            (dpu / 'layer-sha256').write_text(digest)
            (layer / 'disk.bfb').write_text('stock')
            def run_init():
                return subprocess.run([shell, flag, script], env=dict(os.environ, NICO_LOCAL_HOST_ARCH='aarch64'))
            self.assertEqual(run_init().returncode, 0)
            (repo / 'forge-boot-artifacts/blobs/internal/aarch64/qcow-imager.efi').unlink()
            (assets / 'qcow-imager.efi').unlink()
            self.assertNotEqual(run_init().returncode, 0)
            self.assertNotIn('qcow-dpu-extra', pxe)
            self.assertNotIn('dpu-qcow-imager.efi', pxe)
            self.assertIn('host-qcow-output/qcow-imager.efi', pxe)
            self.assertNotIn('asset_root/disk-imaging.sh', pxe)
            staged = example / 'output/control-plane-rshim/build'
            for name in ('build-inputs.json', 'build-go-tools.sh'):
                contents = (staged / name).read_text()
                self.assertNotIn('library/dpu/build/cmd/firmware-installer', contents)
                self.assertNotIn('installer-media', contents)
                self.assertIn('host-firmware-installer', contents)
            for script in ('build-pxe-artifacts.sh', 'build-go-tools.sh', 'provision.sh'):
                subprocess.run(['bash', '-n', str(example / 'output/control-plane-rshim/build' / script)], check=True)
            self.assertLess(pxe.index('builder_ready=false'), pxe.index('if [[ "$builder_ready" == false ]]'))
            self.assertIn('docker image inspect "$builder_image"', pxe)
            self.assertIn('cp -a "$vendor_source/pxe/ipxe" "$work_dir/ipxe"', pxe)
            self.assertLess(pxe.index('cp -a "$vendor_source/pxe/ipxe"'),
                            pxe.index('cp /work/ipxe/local/*.h'))
            recipe = (bmc / 'Image.pkr.hcl').read_text()
            self.assertNotIn('source = "installer"', recipe)
            self.assertNotIn('sudo install -m 0644 /tmp/dpu-installer-template.img', recipe)
            self.assertIn('bmc-proxy', recipe)
            self.assertIn('install-bmc-rshim.sh', recipe)
            self.assertTrue((bmc / 'rshim/guest/prepare-source.py').is_file())
            pin = json.loads((repo / 'examples/rshim/stock-bfb.json').read_text())
            original = (example / 'bmc/build/Image.pkr.hcl').read_text()
            for component, legacy in [('uefi', '4.13.2-12-g943a91640d'), ('bsp', '4.13.2')]:
                pattern = (r'variable "nico_dpu_' + component + r'_firmware" \{\s*'
                           r'type\s*=\s*string\s*default\s*=\s*"([^"\n]+)"')
                self.assertEqual(re.search(pattern, recipe)[1], pin['versions'][component])
                self.assertEqual(re.search(pattern, original)[1], legacy)
            lab = example / 'output/control-plane-rshim/build'
            self.assertEqual((lab / 'publish-dpu-image.sh').read_bytes(), (HERE / 'publish-stock-bfb.py').read_bytes())
            recipe = (lab / 'Image.pkr.hcl').read_text()
            self.assertNotIn('/tmp/vm-public-key', recipe)
            self.assertNotIn('authorize-flavor.py', recipe)

    def test_missing_or_unsafe_stock_firmware_metadata_fails_before_staging(self):
        module = load(HERE / 'prepare-contexts.py')
        for versions in ({'uefi': 'good'}, {'uefi': "bad' value", 'bsp': 'good'},
                         {'uefi': 'good', 'bsp': ''}):
            with self.subTest(versions=versions), tempfile.TemporaryDirectory() as directory:
                repo = Path(directory)
                shared = repo / 'examples/rshim'
                shared.mkdir(parents=True)
                (shared / 'stock-bfb.json').write_text(json.dumps({'versions': versions}))
                with self.assertRaisesRegex(ValueError, 'stock BFB .* version'):
                    module.prepare(repo, REPO / 'library/nico/lab-arm64/build')
                self.assertFalse((repo / 'examples/nico-local/output').exists())

    def test_site_agent_activity_limit_stages_and_rejects_source_drift(self):
        module = load(HERE / 'prepare-contexts.py')
        limiter = load(HERE / 'limit-site-agent.py')
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            profile = repo / 'examples/nico-local/rshim'
            profile.mkdir(parents=True)
            shutil.copy2(HERE / 'limit-site-agent.py', profile)
            destination = module.prepare_nico_images(repo, REPO / 'library/nico/images-arm64/build')
            self.assertIn('limit-site-agent.py', (destination / 'Image.pkr.hcl').read_text())
            self.assertIn('python3 /tmp/nico-limit-site-agent.py "$source_dir"',
                          (destination / 'provision.sh').read_text())
            worker = repo / 'worker.go'
            worker.write_text('worker.New(x, worker.Options{\n\t\t\tWorkflowPanicPolicy: worker.FailWorkflow,\n})\n'.replace('worker.Options{', '\n\t\tworker.Options{'))
            limiter.apply(worker)
            self.assertIn('MaxConcurrentActivityExecutionSize: 2,', worker.read_text())
            with self.assertRaisesRegex(ValueError, 'worker options changed'):
                limiter.apply(worker)

    def test_firmware_verifier_uses_rendered_profile_and_rejects_stale_inventory(self):
        pin = json.loads((REPO / 'examples/rshim/stock-bfb.json').read_text())
        for stale in (None, 'DPU_UEFI', 'DPU_BSP'):
            with self.subTest(stale=stale), tempfile.TemporaryDirectory() as directory:
                repo = Path(directory)
                example = repo / 'examples/nico-local'
                (example / 'output').mkdir(parents=True)
                for name in ('topology.sh', 'verify-firmware.sh'):
                    shutil.copy2(HERE.parent / name, example / name)
                shared = repo / 'examples/rshim'
                shared.mkdir()
                (shared / 'stock-bfb.json').write_text(json.dumps(pin))
                topology = load(HERE.parent / 'render-stack.py').render(2)
                (example / 'output/stack.yaml').write_text(yaml.safe_dump(topology, sort_keys=False))
                inventory = {'BMC_Firmware': 'BF-25.10-20',
                             'DPU_UEFI': '4.13.2-12-g943a91640d', 'DPU_BSP': '4.13.2',
                             'Bluefield_FW_ERoT': '00.02.0195.0000_n02', 'DPU_NIC': '32.47.2682'}
                for name, component in [('DPU_UEFI', 'uefi'), ('DPU_BSP', 'bsp')]:
                    if name != stale:
                        inventory[name] = pin['versions'][component]
                (repo / 'inventory.json').write_text(json.dumps(inventory))
                tools = repo / 'tools'
                tools.mkdir()
                (tools / 'timeout').write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
                (tools / 'vm').write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
root = pathlib.Path(os.environ['FIRMWARE_FIXTURE'])
inventory = json.loads((root / 'inventory.json').read_text())
with (root / 'calls').open('a') as calls:
    calls.write(sys.argv[2] + ' ' + sys.argv[-1] + '\\n')
print(json.dumps({'Version': inventory[sys.argv[-1].rsplit('/', 1)[-1]]}))
''')
                for tool in tools.iterdir():
                    tool.chmod(0o755)
                env = {key: value for key, value in os.environ.items()
                       if key not in ('NICO_LOCAL_BFB_MODE', 'NICO_LOCAL_HOST_COUNT')}
                result = subprocess.run(['sh', str(example / 'verify-firmware.sh')],
                                        env={**env, 'VM_BIN': str(tools / 'vm'),
                                             'PATH': str(tools) + os.pathsep + os.environ['PATH'],
                                             'FIRMWARE_FIXTURE': str(repo)},
                                        capture_output=True, text=True, timeout=30)
                if stale:
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(f'reported {stale} version', result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(len((repo / 'calls').read_text().splitlines()), 10)
                    self.assertIn('stock-rshim modeled BlueField firmware tuple', result.stdout)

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
                    entry.mode = 0o600
                    archive.addfile(entry, io.BytesIO(content))
            def append(command, **kwargs):
                layer = Path(command[command.index('--layer-dir') + 1]) / 'host-image'
                self.assertEqual((layer / 'top-hash').read_text().strip(), top)
                self.assertEqual((layer / 'layer-sha256').read_text().strip(), host_digest)
                self.assertEqual((layer / f'layers/{top[7:]}/disk.qcow2').read_bytes(), payload)
                self.assertEqual((layer / f'layers/{top[7:]}/disk.qcow2').stat().st_mode & 0o777, 0o644)
                self.assertEqual((layer / f'layers/{top[7:]}').stat().st_mode & 0o777, 0o755)
                self.assertIn('io.vm.nico-local.host-image-sha256=' + host_digest, command)
            with patch.dict(os.environ, NICO_LOCAL_INSTALL_IMAGE_METADATA_ROOT=str(root / 'metadata')):
                with patch.object(module.subprocess, 'run', side_effect=append):
                    module.publish(bfb, host, pin={'sha256': module.digest(bfb)})
            self.assertEqual((root / 'metadata/host/top-hash').read_text().strip(), top)

            # New vmctl exports are zstd-compressed, while older bundles use gzip.
            raw = root / 'host.tar'
            with gzip.open(host, 'rb') as source, raw.open('wb') as destination:
                shutil.copyfileobj(source, destination)
            zstd_host = root / 'host-zstd.vmi'
            subprocess.run(['zstd', '-q', '-o', str(zstd_host), str(raw)], check=True)
            with patch.dict(os.environ, NICO_LOCAL_INSTALL_IMAGE_METADATA_ROOT=str(root / 'metadata')):
                with patch.object(module.subprocess, 'run', side_effect=append):
                    module.publish(bfb, zstd_host, pin={'sha256': module.digest(bfb)})

    def test_flavor_retains_nico_native_dataplane_and_virtualizes_only_platform(self):
        flavor = load(HERE / 'prepare-flavor.py').prepare(REPO)
        self.assertEqual(flavor['dpuMode'], 'zero-trust')
        self.assertIn('default_hugepagesz=2M', flavor['grub']['kernelParameters'])
        self.assertIn('WITH_NIC_FW_UPDATE=no', flavor['bfcfgParameters'])
        self.assertIn('device=/dev/vda', flavor['bfcfgParameters'])
        self.assertIn('OVS_DOCA="yes"', next(f['raw'] for f in flavor['configFiles'] if f['path'] == '/etc/mellanox/mlnx-ovs.conf'))
        native = yaml.safe_load((HERE.parent / 'flavors/doca-on-v1.yaml').read_text())['spec']
        self.assertEqual(flavor['configFiles'], native['configFiles'])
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

    def test_compact_platform_hook_propagates_install_and_decode_failures(self):
        module = load(HERE / 'prepare-flavor.py')
        script = 'rshim_install_platform() { return 23; }'
        hook = module.compact_install_hook(script)
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_platform_hook(hook, Path(directory))
        self.assertEqual(result.returncode, 23)
        with patch.object(module.gzip, 'compress', return_value=b'invalid gzip stream'):
            hook = module.compact_install_hook(script)
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_platform_hook(hook, Path(directory))
        self.assertNotEqual(result.returncode, 0)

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

    def test_flavor_leaves_os_up_to_the_stock_driver(self):
        module = load(HERE / 'prepare-flavor.py')
        flavor = module.prepare(REPO)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.install_platform(flavor, root)
            self.assertEqual(result.returncode, 0, result.stderr)
            hook = root / 'usr/local/libexec/nico-mctp-ready'
            dropin = root / 'etc/systemd/system/bfup.service.d/10-rshim-log.conf'
            self.assertFalse(hook.exists())
            self.assertNotIn('NICO_MCTP_BOOT_SIGNAL', dropin.read_text())

    def test_stock_os_has_bootstrap_routes_and_local_registry(self):
        flavor = load(HERE / 'prepare-flavor.py').prepare(REPO)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.install_platform(flavor, root)
            self.assertEqual(result.returncode, 0, result.stderr)
            files = {'/' + str(p.relative_to(root)): p.read_text()
                     for p in root.rglob('*') if p.is_file()}
            for entry in flavor['configFiles']:
                installed = root / entry['path'].lstrip('/')
                self.assertEqual(installed.read_text(), entry['raw'])
                self.assertEqual(installed.stat().st_mode & 0o777, int(entry['permissions'], 8))
            for source, destination, mode in [
                (REPO / 'examples/dpf/native-network.sh', '/usr/local/libexec/rshim-platform-network', 0o755),
                (REPO / 'examples/rshim/cloud-config.py', '/usr/local/libexec/rshim-cloud-config', 0o644),
                (REPO / 'library/dpu/build/native-ovs.sh', '/usr/local/libexec/nico-local-native-ovs', 0o755),
            ]:
                installed = root / destination.lstrip('/')
                self.assertEqual(installed.read_bytes(), source.read_bytes())
                self.assertEqual(installed.stat().st_mode & 0o777, mode)
        network = yaml.safe_load(files['/etc/netplan/40-vmctl-platform.yaml'])['network']['ethernets']
        by_mac = {nic['match']['macaddress']: nic for nic in network.values()
                  if 'macaddress' in nic['match']}
        topology = load(HERE.parent / 'render-stack.py').render(7)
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

    def test_stock_egress_dhcp_leaves_named_data_and_oob_links_unchanged(self):
        flavor = load(HERE / 'prepare-flavor.py').prepare(REPO)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.install_platform(flavor, root)
            self.assertEqual(result.returncode, 0, result.stderr)
            network = yaml.safe_load((root / 'etc/netplan/40-vmctl-platform.yaml').read_text())['network']
        by_mac = {nic['match']['macaddress']: nic for nic in network['ethernets'].values()
                  if 'macaddress' in nic['match']}
        fallback = [nic for nic in network['ethernets'].values()
                    if 'macaddress' not in nic['match']]
        self.assertEqual(len(fallback), 1, 'the stock OS needs DHCP on its unassigned virtio egress NIC')
        egress = fallback[0]
        self.assertEqual(network['renderer'], 'networkd')
        self.assertEqual(egress['match'], {'name': 'eth*', 'driver': 'virtio_net'})
        self.assertTrue(egress['dhcp4'])
        self.assertEqual(egress['dhcp4-overrides'], {'use-routes': True, 'use-dns': False})
        self.assertTrue(egress['optional'])
        self.assertNotIn('set-name', egress)
        self.assertNotIn('routes', egress)

        def matches(name, driver):
            return (fnmatch.fnmatchcase(name, egress['match']['name'])
                    and fnmatch.fnmatchcase(driver, egress['match']['driver']))

        # vmctl adds the egress interface; its MAC and ordinal are not part of
        # the declared topology. Both match fields must constrain the fallback.
        for ordinal in (0, 5, 17):
            self.assertTrue(matches(f'eth{ordinal}', 'virtio_net'))
            self.assertFalse(matches(f'eth{ordinal}', 'mlx5_core'))
            self.assertFalse(matches(f'eth{ordinal}', 'mlx5_core.sf'))
        for name in ('p0', 'p1', 'pf0hpf', 'pf0vf0', 'en3f0pf0sf0', 'lo'):
            self.assertFalse(matches(name, 'virtio_net'))

        renderer = load(HERE.parent / 'render-stack.py')
        for count in range(2, 8):
            topology = renderer.render(count)
            for number in range(1, count + 1):
                with self.subTest(host_count=count, dpu=number):
                    dpu = topology['vms'][f'nico-local-dpf-dpu-{number}']
                    names = ('oob_net0', 'p0virt', 'p1virt', 'host0', 'tmfifo_net0')
                    self.assertEqual(len(dpu['nics']), len(names))
                    for nic, name in zip(dpu['nics'], names):
                        config = by_mac[nic['mac']]
                        self.assertEqual(config['set-name'], name)
                        self.assertFalse(matches(config['set-name'], 'virtio_net'))
                        if name == 'oob_net0':
                            self.assertTrue(config['dhcp4'])
                            self.assertFalse(config['dhcp4-overrides']['use-routes'])
                            self.assertFalse(any(route['to'] in ('default', '0.0.0.0/0')
                                                 for route in config['routes']))
                        else:
                            self.assertFalse(config['dhcp4'])

    def test_stock_dhcp_dns_comes_only_from_the_site_oob_link(self):
        flavor = load(HERE / 'prepare-flavor.py').prepare(REPO)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.install_platform(flavor, root)
            self.assertEqual(result.returncode, 0, result.stderr)
            network = yaml.safe_load((root / 'etc/netplan/40-vmctl-platform.yaml').read_text())['network']
        # CoreDNS inherits the node's non-stub resolver list. An external DHCP
        # resolver in that list can return NXDOMAIN for NICo's .forge names.
        # Site DHCP supplies Unbound, which resolves .forge and forwards public
        # queries; the additional egress NIC supplies only the default route.
        dns_sources = [nic for nic in network['ethernets'].values()
                       if nic.get('dhcp4') and nic.get('dhcp4-overrides', {}).get('use-dns', True)]
        self.assertEqual({nic.get('set-name') for nic in dns_sources}, {'oob_net0'})
        self.assertTrue(network['ethernets']['vm_egress']['dhcp4-overrides']['use-routes'])
        renderer = load(HERE.parent / 'render-stack.py')
        dns_macs = {nic['match']['macaddress'] for nic in dns_sources}
        for count in range(2, 8):
            topology = renderer.render(count)
            for number in range(1, count + 1):
                with self.subTest(host_count=count, dpu=number):
                    dpu = topology['vms'][f'nico-local-dpf-dpu-{number}']
                    self.assertIn(dpu['nics'][0]['mac'], dns_macs)
                    self.assertTrue(all(nic['mac'] not in dns_macs for nic in dpu['nics'][1:]))


if __name__ == '__main__':
    unittest.main()
