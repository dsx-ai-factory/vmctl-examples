#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Apply the fixture's placement via the supported Core API, preserving boot NICs.

NICO_ASTRA_RPC_COMMAND is a JSON argv prefix for an authenticated grpcurl, possibly
through vm shell/kubectl exec. It must not contain credential plaintext. Successful
RPC bodies are consumed in memory; only host indices and placement counts print.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent


def snake(value):
    if isinstance(value, dict):
        return {re.sub(r'(?<!^)(?=[A-Z])', '_', key).lower(): snake(v) for key, v in value.items()}
    if isinstance(value, list):
        return [snake(v) for v in value]
    return value


def placed_nics(existing, placements, boot_mac=None):
    if not existing and boot_mac:
        existing = [{'mac_address': boot_mac, 'nic_type': 'BF4', 'primary': True,
                     'role': 'EXPECTED_INTERFACE_ROLE_HOST', 'network_segment_type': 'ADMIN',
                     'ip_allocation': 'EXPECTED_INTERFACE_IP_ALLOCATION_DYNAMIC'}]
    primary = [nic for nic in existing if nic.get('primary')]
    if len(primary) != 1 or primary[0].get('nic_type') == 'CX9':
        raise ValueError('Expected exactly one existing BF4 primary boot interface')
    if len(placements) != 32:
        raise ValueError('Expected all 32 CX9 placements')
    result = [copy.deepcopy(n) for n in existing if n.get('nic_type') != 'CX9']
    for nic in copy.deepcopy(placements):
        nic['role'] = 'EXPECTED_INTERFACE_ROLE_HOST'
        nic['ip_allocation'] = ('EXPECTED_INTERFACE_IP_ALLOCATION_FIXED' if nic.get('fixed_ip')
                                else 'EXPECTED_INTERFACE_IP_ALLOCATION_DYNAMIC')
        nic['network_segment_type'] = 'UNDERLAY'
        result.append(nic)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--endpoint', default='nico-api.nico-system.svc.cluster.local:443')
    parser.add_argument('--create', action='store_true',
                        help='Create fresh expected machines with complete placement in one API batch')
    parser.add_argument('--rack-id', default='nico-local-nvlink-rack')
    options = parser.parse_args()
    prefix = json.loads(os.environ['NICO_ASTRA_RPC_COMMAND'])
    if not isinstance(prefix, list) or not prefix or not all(isinstance(x, str) for x in prefix):
        raise ValueError('NICO_ASTRA_RPC_COMMAND must be a nonempty JSON argv array')
    def rpc(method, request=None):
        result = subprocess.run(prefix + ['-d', '@', options.endpoint, 'forge.Forge.' + method],
                                input=json.dumps(request or {}), text=True,
                                capture_output=True, timeout=90)
        if result.returncode:
            # Do not echo successful API bodies, request credentials, or argv.
            raise RuntimeError(f'{method} failed (grpcurl exit {result.returncode})')
        return snake(json.loads(result.stdout or '{}'))
    placements = json.loads((HERE / 'placement-nics.json').read_text())
    segments = rpc('FindNetworkSegmentsByIds', rpc('FindNetworkSegmentIds')).get('network_segments', [])
    by_name = {s.get('metadata', {}).get('name'): s for s in segments}
    for rail in range(4):
        for plane in range(2):
            name = f'nico-astra-r{rail}-s{plane}'
            prefix_cidr = f'100.{96 + plane * 8 + rail}.0.0/24'
            if name in by_name:
                if by_name[name]['config']['prefixes'][0]['prefix'] != prefix_cidr:
                    raise ValueError('Existing underlay prefix differs: ' + name)
            else:
                rpc('CreateNetworkSegment', {'name': name, 'mtu': 9000, 'segment_type': 'UNDERLAY',
                    'prefixes': [{'prefix': prefix_cidr, 'reserve_first': 1}]})
    if options.create:
        machines = []
        for node in (1, 2):
            machine = {
                'bmc_mac_address': f'02:00:00:{node:02x}:00:04',
                # Public factory defaults of this fresh example BMC image.
                'bmc_username': 'root', 'bmc_password': 'factory_password',
                'chassis_serial_number': f'020000{node:02x}0004',
                'fallback_dpu_serial_numbers': [f'MT020000{node:02x}0003'],
                'metadata': {'name': f'nico-local-dpf-host-{node}'},
                'is_dpf_enabled': True,
                'host_lifecycle_profile': {'disable_lockdown': True},
                'host_nics': placed_nics([], placements[str(node)], f'02:00:00:{node:02x}:00:02'),
            }
            if options.rack_id:
                machine['rack_id'] = {'id': options.rack_id}
            machines.append(machine)
        response = rpc('CreateExpectedMachines', {
            'expected_machines': {'expected_machines': machines}, 'accept_partial_results': False})
        results = response.get('results', [])
        if len(results) != 2 or not all(result.get('success') for result in results):
            raise RuntimeError('Core did not confirm both expected-machine creations')
    requests, before = [], {}
    for node in (1, 2):
        mac = f'02:00:00:{node:02x}:00:04'
        current = rpc('GetExpectedMachine', {'bmc_mac_address': mac})
        before[node] = current.get('host_nics', [])
        nics = placed_nics(before[node], placements[str(node)], f'02:00:00:{node:02x}:00:02')
        requests.append({'expected_machine': {'id': current['id'], 'host_nics': nics},
                         'update_mask': 'hostNics'})
    for node in (1, 2):
        current = rpc('GetExpectedMachine', {'bmc_mac_address': f'02:00:00:{node:02x}:00:04'})
        if current.get('host_nics', []) != before[node]:
            raise ValueError('Expected inventory changed during preflight')
    rpc('PatchExpectedMachines', {'patches': requests})
    for node in (1, 2):
        current = rpc('GetExpectedMachine', {'bmc_mac_address': f'02:00:00:{node:02x}:00:04'})
        nics = current.get('host_nics', [])
        if sum(bool(n.get('astra_placement')) for n in nics) != 32:
            raise ValueError(f'Host {node} placement verification failed')
        if sum(bool(n.get('primary')) for n in nics) != 1:
            raise ValueError(f'Host {node} lost its primary boot interface')
        print(f'Host {node}: verified 32 placements and preserved primary boot interface')


if __name__ == '__main__':
    main()
