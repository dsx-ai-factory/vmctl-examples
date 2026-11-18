#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import os
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

EXAMPLE = Path(__file__).resolve().parents[2]
REPO = EXAMPLE.parents[1]

class BMCImageTest(unittest.TestCase):
    def test_first_boot_service_ownership(self):
        for role, profile in (('Host BMC', 'test'), ('DPU BMC', 'test'), ('Host BMC', 'nvidia_dgx_vr'), ('DPU BMC', 'nvidia_dgx_vr'), ('DPU BMC', 'dell_poweredge_r760_bf4')):
            with self.subTest(role=role, profile=profile), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                def put(path, contents, executable=False):
                    target = root / path.lstrip('/')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(contents)
                    if executable:
                        target.chmod(0o755)
                put('/etc/vm/bmc-defaults', 'BMC_MOCK_IMAGE=test\n')
                put('/etc/vm/nico-local-defaults', '\n'.join(f'{name}=test' for name in (
                    'BMC_HARDWARE_PROFILE', 'BMC_DPU_COUNT', 'BMC_DPU_BMC_FIRMWARE',
                    'BMC_DPU_UEFI_FIRMWARE', 'BMC_DPU_BSP_FIRMWARE', 'BMC_DPU_CEC_FIRMWARE', 'BMC_DPU_NIC_FIRMWARE')))
                put('/etc/vm/environment', f'BMC_HARDWARE_PROFILE={profile}\n')
                put('/usr/local/libexec/vm-interface-discovery', (EXAMPLE / 'bmc/build/interface-discovery.sh').read_text())
                put('/usr/local/libexec/vm-library-authorize-key', '#!/bin/sh\nexit 0\n', True)
                put('/sys/class/dmi/id/product_name', role)
                put('/sys/class/dmi/id/product_serial', '3')
                put('/sys/class/net/eth1/address', '02:00:00:03:00:' + ('04' if role == 'Host BMC' else '01'))
                put('/sys/class/net/eth2/address', '52:54:00:12:34:56')
                (root / 'etc/netplan').mkdir()
                for command in ('netplan', 'systemctl'):
                    put('/bin/' + command, f'#!/bin/sh\nprintf "{command} %s\\n" "$*" >>"$TEST_LOG"\n', True)
                source = (EXAMPLE / 'bmc/build/first-boot.sh').read_text()
                for prefix in ('/etc/', '/usr/local/', '/sys/'):
                    source = source.replace(prefix, str(root) + prefix)
                result = subprocess.run(['sh', '-eu'], input=source, text=True, capture_output=True,
                    env={**os.environ, 'PATH': str(root / 'bin') + ':' + os.environ['PATH'], 'TEST_LOG': str(root / 'calls'), 'VM_SYS_CLASS_NET_DIR': str(root / 'sys/class/net')})
                self.assertEqual(result.returncode, 0, result.stderr)
                environment = (root / 'etc/vm/environment').read_text()
                calls = (root / 'calls').read_text()
                self.assertIn('systemctl enable --now vm-bmc-mock.service', calls)
                uses_proxy = role == 'DPU BMC' and profile == 'test'
                self.assertEqual('BMC_PORT=8443' in environment, uses_proxy)
                self.assertEqual('systemctl enable --now nico-local-bmc-proxy.service' in calls, uses_proxy)

    def test_oob_service_address_survives_proxy_removal(self):
        spec = importlib.util.spec_from_file_location('service_uplink', EXAMPLE / 'configure-service-uplink.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        config = module.configuration({})
        self.assertEqual(config['nico-oob'], ('nico-vm-oob', '05-vm-nico-oob.network',
                                            '[Network]\nAddress=192.168.50.250/24\n'))
        script = module.guest_script(*config['nico-oob'])
        self.assertIn('/etc/systemd/network/05-vm-nico-oob.network.d', script)
        self.assertIn('networkctl reconfigure nico-vm-oob', script)

    def test_status_network_survives_installer_reboot(self):
        contents = (EXAMPLE / 'dpu/build/Image.pkr.hcl').read_text()
        self.assertIn('native-v1', contents)
        self.assertIn('/usr/local/libexec/vm-dpu-first-boot', contents)

    def test_proxy_and_assets_belong_to_library_derived_bmc(self):
        recipe = (EXAMPLE / 'bmc/build/Image.pkr.hcl').read_text()
        self.assertIn('"library/bmc-arm64:latest" : "library/bmc-amd64:latest"', recipe)
        for asset in ('nico-local-bmc-proxy', 'dpu-installer-template.img', 'nico-local-run-bmc-proxy', 'nico-local-bmc-proxy.service'):
            self.assertIn('sudo install', recipe)
            self.assertIn(asset, recipe)
        lab = REPO / 'library/nico/lab/build'
        for name in ('Image.pkr.hcl', 'provision.sh', 'provision-lab.sh'):
            contents = (lab / name).read_text()
            for obsolete in ('nico-local-bmc-proxy', 'dpf-redfish-proxy@', 'enable-dpf-compatibility'):
                self.assertNotIn(obsolete, contents)
        self.assertFalse((lab / 'enable-dpf-compatibility.sh').exists())

if __name__ == '__main__':
    unittest.main()
