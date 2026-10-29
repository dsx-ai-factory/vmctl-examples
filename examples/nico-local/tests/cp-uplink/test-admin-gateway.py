# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

EXAMPLE = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, EXAMPLE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GATEWAY = load('configure-admin-gateway')
PXE = load('configure-routed-pxe')


def hbn(host, vni=61325):
    return f'''vrf vpc_{vni}
 vni {vni}
 ip route 192.168.49.{host}/32 vlan175
exit-vrf
router bgp 4268060438 vrf vpc_{vni}
 address-family l2vpn evpn
  route-target import 4266030000:50100
  route-target export 4266030000:50400
 exit-address-family
exit
'''


class AdminGatewayTest(unittest.TestCase):
    def test_tenant_route_probe_inherits_detected_architecture(self):
        setup = (EXAMPLE / 'configure-tenant.sh').read_text().split('# Install the return path', 1)[0]
        for arch in ('aarch64', 'x86_64'):
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for name in ('topology.sh', 'host-platform.sh'):
                    (root / name).write_text((EXAMPLE / name).read_text())
                (root / 'uname').write_text('#!/bin/sh\necho ' + arch + '\n')
                (root / 'uname').chmod(0o755)
                env = {k: v for k, v in os.environ.items() if k not in ('NICO_LOCAL_HOST_ARCH', 'NICO_LOCAL_HOST_COUNT')}
                env['PATH'] = str(root) + os.pathsep + env['PATH']
                subprocess.run(['bash', '-ec', setup + '\ntest "$NICO_LOCAL_HOST_ARCH" = ' + arch,
                                str(root / 'configure-tenant.sh')], env=env, check=True, capture_output=True)

    def test_run_exports_rendered_host_count_after_prepare(self):
        for count in (2, 3):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for name in ('run.sh', 'topology.sh', 'host-platform.sh'):
                    (root / name).write_text((EXAMPLE / name).read_text())
                (root / 'progress.sh').write_text(
                    'nico_timed_stage() { shift; "$@"; }\n'
                    'nico_watch_onboarding() { :; }\n')
                (root / 'output').mkdir()
                stack = ''.join(f'  nico-local-dpf-host-{i}:\n' for i in range(1, count + 1))
                (root / 'prepare.sh').write_text(
                    '#!/bin/sh\ncat > "$(dirname "$0")/output/stack.yaml" <<\'STACK\'\n'
                    + stack + 'STACK\nprintf \'prepare\\n\' >> "$CALL_LOG"\n')
                for name in ('enroll.sh', 'provision-dpf.sh', 'verify-dpf.sh', 'configure-tenant.sh'):
                    (root / name).write_text('#!/bin/sh\nset -eu\ntest "$NICO_LOCAL_HOST_COUNT" = "$EXPECTED_COUNT"\n'
                        + 'printf \'%s\\n\' \'' + name + '\' >> "$CALL_LOG"\n')
                (root / 'vm').write_text('#!/bin/sh\necho registry/cni@sha256:fixture\n')
                (root / 'verify-admin-routes.py').write_text(
                    'import os\nwith open(os.environ["CALL_LOG"], "a") as log: log.write("verify-admin-routes.py\\n")\n')
                (root / 'configure-admin-gateway.py').write_text(
                    'import os\nassert os.environ["NICO_LOCAL_HOST_COUNT"] == os.environ["EXPECTED_COUNT"]\n'
                    'with open(os.environ["CALL_LOG"], "a") as log: log.write("configure-admin-gateway.py\\n")\n'
                    'if os.environ.get("FAIL_GATEWAY"): raise SystemExit(7)\n')
                for path in root.iterdir():
                    if path.is_file():
                        path.chmod(0o755)
                env = {k: v for k, v in os.environ.items() if k != 'NICO_LOCAL_HOST_COUNT'}
                env.update(VM_BIN=str(root / 'vm'), EXPECTED_COUNT=str(count), CALL_LOG=str(root / 'calls'))
                subprocess.run(['bash', str(root / 'run.sh')], env=env, check=True, capture_output=True)
                expected = ['prepare', 'enroll.sh', 'provision-dpf.sh', 'verify-dpf.sh',
                            'configure-admin-gateway.py', 'verify-admin-routes.py', 'configure-tenant.sh']
                self.assertEqual((root / 'calls').read_text().splitlines(), expected)
                (root / 'calls').unlink()
                result = subprocess.run(['bash', str(root / 'run.sh')],
                    env=dict(env, FAIL_GATEWAY='1'), capture_output=True)
                self.assertEqual(result.returncode, 7)
                self.assertEqual((root / 'calls').read_text().splitlines(), expected[:-2])

    def test_discovery_is_independent_of_allocated_vni_and_host_order(self):
        s = GATEWAY.combine([hbn(7, 65001), hbn(5, 65001), hbn(6, 65001)])
        self.assertEqual(s['vni'], 65001)
        self.assertEqual(s['prefixes'], [f'192.168.49.{i}/32' for i in (5, 6, 7)])

    def test_hbn_routes_must_match_the_stack_leases(self):
        settings = GATEWAY.combine([hbn(5), hbn(6)])
        GATEWAY.check_leases(settings, '02:00:00:02:00:02=192.168.49.6,02:00:00:01:00:02=192.168.49.5')
        with self.assertRaises(ValueError) as caught:
            GATEWAY.check_leases(GATEWAY.combine([hbn(5)]),
                                 '02:00:00:01:00:02=192.168.49.5,02:00:00:02:00:02=192.168.49.6')
        self.assertEqual(str(caught.exception),
                         'HBN admin host routes differ from the stack host leases\n'
                         '  expected: 192.168.49.5/32, 192.168.49.6/32\n'
                         '  actual: 192.168.49.5/32')

    def test_incomplete_or_conflicting_inventory_fails_before_mutations(self):
        for configs in ([], [hbn(5), hbn(6, 65001)]):
            with self.assertRaises(ValueError):
                GATEWAY.combine(configs)
        with self.assertRaises(ValueError):
            GATEWAY.discover(hbn(5).replace(':50400', ':50200'))

    def test_route_discovery_deduplicates_rollout_pods_without_fixed_count(self):
        for hosts in ((5,), (5, 6, 7), (5, 5, 6, 7)):
            with self.subTest(hosts=hosts):
                self.assertEqual(GATEWAY.combine([hbn(host) for host in hosts])['prefixes'],
                                 [f'192.168.49.{host}/32' for host in sorted(set(hosts))])

    def test_gateway_checks_leases_and_delegates_forwarding_without_routing_the_cp(self):
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            output = ''
            if 'pods' in command:
                output = json.dumps({'items': [{'metadata': {'name': name},
                    'status': {'containerStatuses': [{'name': 'doca-hbn', 'ready': True}]}}
                    for name in ('hbn1', 'hbn2', 'hbn3')] + [
                        {'metadata': {'name': 'pending'}, 'status': {'containerStatuses': [
                            {'name': 'doca-hbn', 'ready': False}]}}]})
            elif 'show running-config' in command:
                self.assertNotIn('pending', command)
                output = hbn(next(4 + n for n in (1, 2, 3) if f'hbn{n}' in command))
            return subprocess.CompletedProcess(command, 0, output, '')
        with tempfile.TemporaryDirectory() as directory:
            stack = Path(directory) / 'stack.yaml'
            stack.write_text(json.dumps({'vms': {'nico-local-dpf-nico': {'env': {'NICO_LOCAL_HOST_LEASES': {
                'value': ','.join(f'02:00:00:0{n}:00:02=192.168.49.{n + 4}' for n in (1, 2, 3))}}}}}))
            with patch.dict(GATEWAY.os.environ, {'NICO_LOCAL_HOST_COUNT': '3',
                                                 'NICO_LOCAL_STACK_FILE': str(stack)}), \
                    patch.object(GATEWAY.subprocess, 'run', side_effect=run):
                self.assertEqual(GATEWAY.main(), 0)
        tor = next(c[-1] for c in calls if 'nico-local-dpf-tor' in c)
        self.assertEqual(tor, 'systemctl start nico-local-evpn-gateway.service\n')
        self.assertNotIn('systemctl restart frr', tor)
        # The control plane's return routes come with the transit, at stack up.
        self.assertFalse([c for c in calls if 'nico-local-dpf-nico' in c])

    def test_pxe_keeps_oob_and_removes_only_admin(self):
        oob = {'name': 'vm-oob', 'interface': 'oob', 'ips': ['192.168.50.201/32']}
        deployment = {'spec': {'template': {'metadata': {'annotations': {
            'k8s.v1.cni.cncf.io/networks': json.dumps([
                {'name': 'vm-admin', 'interface': 'admin'}, oob])}}}}}
        patch = PXE.attachment_patch(deployment)
        networks = patch['spec']['template']['metadata']['annotations']['k8s.v1.cni.cncf.io/networks']
        self.assertEqual(json.loads(networks), [oob])
        self.assertEqual(PXE.attachment_patch(patch), patch)

    def test_existing_routed_attachment_does_not_restart_pod_for_formatting(self):
        raw = '[{"name":"vm-oob"},{"name":"vm-fabric"}]'
        deployment = {'spec': {'template': {'metadata': {'annotations': {
            'k8s.v1.cni.cncf.io/networks': raw}}}}}
        self.assertEqual(PXE.attachment_patch(deployment), deployment)

    def test_routed_services_update_both_pxe_and_api(self):
        networks = [{'name': 'vm-admin'}, {'name': 'vm-oob'}, {'name': 'vm-fabric'}]
        deployment = {'spec': {'template': {'metadata': {'annotations': {
            'k8s.v1.cni.cncf.io/networks': json.dumps(networks)}}}}}
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, json.dumps(deployment), '')
        with patch.object(PXE.subprocess, 'run', side_effect=run):
            self.assertEqual(PXE.main(), 0)
        for name in ('nico-pxe', 'nico-api'):
            mutations = [c for c in calls if 'patch' in c and 'deployment/' + name in c]
            self.assertEqual(len(mutations), 1)
            result = json.loads(mutations[0][-1])
            attachments = json.loads(result['spec']['template']['metadata']['annotations'][
                'k8s.v1.cni.cncf.io/networks'])
            self.assertEqual(attachments, networks[1:])

    def test_service_pool_is_separate_from_admin_and_oob(self):
        import yaml
        stack = yaml.safe_load((EXAMPLE / 'vm.yaml').read_text())
        import ipaddress
        env = {k: v['value'] for k, v in stack['vms']['nico-local-dpf-nico']['env'].items() if 'value' in v}
        admin = ipaddress.ip_network(env['NICO_SITE_ADMIN_PREFIX'])
        oob = ipaddress.ip_network(env['NICO_SITE_BMC_PREFIX'])
        for name, value in env.items():
            if name.startswith('NICO_SITE_') and ('VIP' in name or 'METALLB_' in name):
                for address in value.replace('-', ',').split(','):
                    ip = ipaddress.ip_address(address)
                    self.assertNotIn(ip, admin)
                    self.assertNotIn(ip, oob)
        self.assertEqual(env['NICO_SITE_PXE_VIP'], '192.168.51.201')
        image = (EXAMPLE / 'dpu/build/Image.pkr.hcl').read_text()
        self.assertIn("NICO_BOOTSTRAP_SERVICE_CIDR='192.168.51.0/24'", image)
        self.assertIn("NICO_BOOTSTRAP_SERVICE_GATEWAY='192.168.50.250'", image)



if __name__ == '__main__':
    unittest.main()
