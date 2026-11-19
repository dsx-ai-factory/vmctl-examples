#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import json
import io
import subprocess
from pathlib import Path
import runpy
import tomllib
import unittest
from unittest.mock import patch
import yaml

HERE = Path(__file__).resolve().parent
merge_site = runpy.run_path(str(HERE / 'configure.py'))['merge_site']


class SiteTests(unittest.TestCase):
    def test_kube_retries_refused_connection_with_identical_patch(self):
        fn = runpy.run_path(str(HERE / 'configure.py'))['kube']
        replies = [subprocess.CompletedProcess(['kubectl'], 1, '', 'The connection to the server 127.0.0.1:16443 was refused - did you specify the right host or port?'),
                   subprocess.CompletedProcess(['kubectl'], 0, 'patched', '')]
        with patch('subprocess.run', side_effect=replies) as run, patch('time.sleep'):
            self.assertEqual(fn('patch', 'configmap', 'example', data={'data': {'key': 'value'}}), 'patched')
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0], run.call_args_list[1])

    def test_kube_preserves_immutable_configuration_failure(self):
        fn = runpy.run_path(str(HERE / 'configure.py'))['kube']
        reply = subprocess.CompletedProcess(['kubectl'], 1, '', 'DPUFlavor field is immutable: value "connection refused"')
        with patch('subprocess.run', return_value=reply) as run, patch('time.sleep') as sleep, \
                patch('sys.stderr', new_callable=io.StringIO) as stderr, \
                self.assertRaises(subprocess.CalledProcessError):
            fn('apply', '-f', '-')
        self.assertEqual(run.call_count, 1)
        sleep.assert_not_called()
        self.assertIn('immutable', stderr.getvalue())

    def test_kube_refused_connection_retry_is_bounded(self):
        fn = runpy.run_path(str(HERE / 'configure.py'))['kube']
        reply = subprocess.CompletedProcess(['kubectl'], 1, '', 'dial tcp 127.0.0.1:16443: connect: connection refused')
        with patch('subprocess.run', return_value=reply) as run, \
                patch('time.monotonic', side_effect=[0, 121]), patch('time.sleep') as sleep, \
                patch('sys.stderr', new_callable=io.StringIO), \
                self.assertRaises(subprocess.CalledProcessError):
            fn('get', 'configmaps')
        self.assertEqual(run.call_count, 1)
        sleep.assert_not_called()

    def test_spectrum_x_pool_is_supplied_and_existing_pool_preserved(self):
        fragment = (HERE / 'site.toml').read_text()
        original = '[pools.vni]\ntype = "integer"\n[[pools.vni.ranges]]\nstart = "1024500"\nend = "1024599"\n'
        result = merge_site(original, fragment)
        pools = tomllib.loads(result)['pools']
        self.assertEqual(pools['vni'], tomllib.loads(original)['pools']['vni'])
        self.assertEqual(pools['dpa-vni']['ranges'], [{'start': '1024600', 'end': '1024699'}])
        self.assertEqual(merge_site(result, fragment), result)
        custom = result.replace('1024600', '2024600').replace('1024699', '2024699')
        self.assertEqual(merge_site(custom, fragment), custom)

    def test_release_operator_config_matches_redfish_provisioning(self):
        rendered = (HERE / 'dpfoperatorconfig.yaml.tmpl').read_text().replace(
            '${NICO_DPF_K8S_API_VIP}', '192.168.50.250').replace(
            '${NICO_DPF_K8S_API_PORT}', '16443')
        spec = yaml.safe_load(rendered)['spec']
        self.assertEqual(spec['deploymentMode'], 'zero-trust')
        self.assertTrue(spec['provisioningController']['installInterface'][
            'installViaRedfish']['skipDPUNodeDiscovery'])
        self.assertEqual(spec['overrides']['kubernetesAPIServerPort'], 16443)
        self.assertEqual(spec['networking']['highSpeedMTU'], 9216)

    def test_replaces_old_static_weave_interfaces_and_preserves_other_services(self):
        old = '''sitename = "test"
[unrelated]
enabled = true
[dpf]
enabled = true
deployment_scoped_service_interfaces = false
[dpf.services.fmds]
helm_version = "keep"
[ewethers_config]
subnet_mask = 24
[dpf.deployments.bf4_astra]
flavor_name = "old"
[dpf.deployments.bf4_astra.extra_services.doca_weave_flow_controller.extra_helm_values]
interfaces = ["old-global-interface"]
[unrelated.nested]
value = "keep"
'''
        fragment = (HERE / 'site.toml').read_text()
        result = merge_site(old, fragment)
        data = tomllib.loads(result)
        self.assertEqual(data['sitename'], 'test')
        self.assertEqual(data['unrelated']['nested']['value'], 'keep')
        self.assertEqual(data['dpf']['services']['fmds']['helm_version'], 'keep')
        self.assertTrue(data['dpf']['deployment_scoped_service_interfaces'])
        self.assertEqual(data['ewethers_config']['subnet_mask'], 11)
        self.assertNotIn('old-global-interface', result)
        self.assertEqual(merge_site(result, fragment), result)

    def test_astra_uses_observed_external_host_controller(self):
        old = '[vmaas_config.bridging]\nhbn_bridge = "old"\n[vmaas_config.bridging.host_representor_intercept_bridging.pf0hpf]\nbridge = "old"\ndpf_interface = { controller_id = 0, pf_id = 0 }\n[vmaas_config.other]\nkeep = true\n'
        result = merge_site(old, (HERE / 'site.toml').read_text())
        data = tomllib.loads(result)['vmaas_config']
        self.assertTrue(data['other']['keep'])
        ports = data['bridging']['host_representor_intercept_bridging']
        self.assertEqual(len(ports), 15)
        for port in ports.values():
            self.assertEqual(port['dpf_interface']['controller_id'], 1)
            self.assertEqual(port['dpf_interface']['pf_id'], 0)
        self.assertEqual(merge_site(result, (HERE / 'site.toml').read_text()), result)

    def test_boot_hook_updates_both_aliases_before_api_start(self):
        namespace = runpy.run_path(str(HERE / 'configure.py'))
        calls = []
        def kube(*args, data=None):
            calls.append((args, data))
            if args[:2] == ('get', 'deployment/nico-api'):
                return json.dumps({'spec': {'replicas': 0}})
            if args[:2] == ('get', 'configmap'):
                return json.dumps({'data': {k: '[unrelated]\nkeep = true\n' for k in (
                    'carbide-api-site-config.toml', 'nico-api-site-config.toml')}})
            if args[:2] == ('get', 'dpfoperatorconfigs'):
                return json.dumps({'items': [{'metadata': {'name': 'dpfoperatorconfig'}}]})
            if args[:2] == ('get', 'configmaps'):
                return json.dumps({'items': [{'metadata': {'name': 'dhcp'},
                    'data': {'kea_config.json': '{"Dhcp4": {}}'}}]})
            return '{}'
        namespace['configure'].__globals__['kube'] = kube
        namespace['configure'](before_api_start=True)
        site = [data['data'] for args, data in calls if args[:3] == (
            'patch', 'configmap', 'nico-api-site-config-files')][0]
        self.assertEqual(len(site), 2)
        for value in site.values():
            parsed = tomllib.loads(value)
            self.assertTrue(parsed['ewethers_config']['astra_enabled'])
            self.assertTrue(parsed['dpf']['deployment_scoped_service_interfaces'])
            self.assertTrue(parsed['unrelated']['keep'])
        self.assertFalse(any(args[0] == 'rollout' for args, _ in calls))

    def test_boot_hook_rejects_running_api_before_writes(self):
        namespace = runpy.run_path(str(HERE / 'configure.py'))
        calls = []
        def kube(*args, data=None):
            calls.append((args, data))
            return '{"spec": {"replicas": 1}}'
        namespace['configure'].__globals__['kube'] = kube
        with self.assertRaisesRegex(ValueError, 'scaled to zero'):
            namespace['configure'](before_api_start=True)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0][1])

    def test_rejects_invalid_original_before_replacing_it(self):
        with self.assertRaises(tomllib.TOMLDecodeError):
            merge_site('[broken', (HERE / 'site.toml').read_text())

    def test_hardware_guard_precedes_any_write(self):
        namespace = runpy.run_path(str(HERE / 'configure.py'))
        calls = []
        def kube(*args, data=None):
            calls.append((args, data))
            return '{"items": [{"metadata": {"name": "existing-dpu"}}]}'
        namespace['configure'].__globals__['kube'] = kube
        with self.assertRaisesRegex(ValueError, 'before hardware enrollment'):
            namespace['configure']()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0][0], 'get')
        self.assertIsNone(calls[0][1])


class PlacementTests(unittest.TestCase):
    def test_fresh_primary_and_full_placement(self):
        fn = runpy.run_path(str(HERE.parent / 'enroll-placement.py'))['placed_nics']
        placements = json.loads((HERE.parent / 'placement-nics.json').read_text())['1']
        rows = fn([], placements, '02:00:00:01:00:02')
        self.assertEqual(len(rows), 33)
        self.assertTrue(rows[0]['primary'])
        self.assertEqual(sum('astra_placement' in row for row in rows), 32)
        self.assertEqual(fn(rows, placements), rows)
        self.assertEqual(sum(row['ip_allocation'] == 'EXPECTED_INTERFACE_IP_ALLOCATION_FIXED'
                             for row in rows), 8)

    def test_ambiguous_primary_rejected(self):
        fn = runpy.run_path(str(HERE.parent / 'enroll-placement.py'))['placed_nics']
        with self.assertRaisesRegex(ValueError, 'primary boot interface'):
            fn([{'primary': True}, {'primary': True}], [{}] * 32)


if __name__ == '__main__':
    unittest.main()
