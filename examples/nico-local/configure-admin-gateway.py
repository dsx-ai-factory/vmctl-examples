#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Check HBN's admin host routes against the stack's host leases.

configure-service-uplink.py installs the control plane's return route for each
host lease when the stack comes up, before NICo first network-boots a host.
This step runs after DPF provisioning: it requires HBN's admin VRF to route
exactly those leases, and asks the ToR to reconcile its EVPN contexts now
rather than on its next timer tick. verify-admin-routes.py then checks routing
end to end.
"""
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys

EXAMPLE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location('service_uplink', EXAMPLE / 'configure-service-uplink.py')
uplink = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(uplink)
BEGIN = '! BEGIN NICO ADMIN GATEWAY\n'
END = '! END NICO ADMIN GATEWAY\n'


def discover(config):
    # Select by NICo's admin route target, not a lab run's allocated VRF ID.
    blocks = re.findall(r'^router bgp \d+ vrf (\S+)\n(.*?)(?=^exit\n)',
                        config, re.M | re.S)
    admins = [(name, body) for name, body in blocks
              if re.search(r'^  route-target export \d+:50400$', body, re.M)]
    if len(admins) != 1:
        raise ValueError('expected one HBN admin VRF exporting route-target :50400')
    name, body = admins[0]
    if not re.fullmatch(r'vpc_\d+', name):
        raise ValueError('invalid HBN admin VRF name')
    vrfs = re.findall(r'^vrf ' + re.escape(name) + r'\n(.*?)^exit-vrf$',
                      config, re.M | re.S)
    if len(vrfs) != 1:
        raise ValueError('missing HBN admin VRF definition')
    vnis = re.findall(r'^ vni (\d+)$', vrfs[0], re.M)
    if len(vnis) != 1 or not 1 <= int(vnis[0]) <= 16777215:
        raise ValueError('invalid HBN admin VNI')
    hosts = re.findall(r'^ ip route (\S+/32) (vlan\d+)$', vrfs[0], re.M)
    if not hosts:
        raise ValueError('HBN has not installed admin host routes')
    hosts = [(str(ipaddress.IPv4Network(prefix)), interface) for prefix, interface in hosts]
    export = re.findall(r'^  route-target export (\d+:50400)$', body, re.M)
    service = re.findall(r'^  route-target import (\d+:50100)$', body, re.M)
    if len(export) != 1 or len(service) != 1:
        raise ValueError('expected one admin and service route-target pair')
    return {'vni': int(vnis[0]), 'admin_rt': export[0], 'service_rt': service[0],
            'hosts': hosts}


def combine(configs):
    if not configs:
        raise ValueError("no ready HBN pods available for admin route discovery")
    result = discover(configs[0])
    hosts = []
    for config in configs:
        item = discover(config)
        if any(item[k] != result[k] for k in ('vni', 'admin_rt', 'service_rt')):
            raise ValueError('HBN pods disagree on admin VNI or route targets')
        hosts.extend(prefix for prefix, interface in item['hosts'])
    result['prefixes'] = sorted(set(hosts), key=ipaddress.IPv4Network)
    return result


def check_leases(settings, leases):
    """HBN must route exactly the host leases the control plane returns to."""
    expected = [f'{address}/32' for address in uplink.lease_addresses(leases)]
    if settings['prefixes'] != expected:
        raise ValueError('HBN admin host routes differ from the stack host leases\n'
                         f'  expected: {", ".join(expected)}\n'
                         f'  actual: {", ".join(settings["prefixes"]) or "none"}')


def main():
    vm = os.environ.get('VM_BIN', 'vm')
    namespace = os.environ.get('NICO_LOCAL_DPF_NAMESPACE', 'dpf-operator-system')
    def run(args):
        return subprocess.run(args, check=True, text=True, capture_output=True, timeout=150).stdout
    def dpu(*args):
        return run([str(EXAMPLE / 'guest-dpu-kubectl.sh'), '--request-timeout=30s',
                    '-n', namespace, *args])
    def guest(machine, script):
        return run([vm, 'shell', 'nico-local-dpf-' + machine, '--', 'sudo', 'sh', '-ec', script])
    try:
        pods = json.loads(dpu('get', 'pods', '-o', 'json'))['items']
        names = [p['metadata']['name'] for p in pods
                 if not p['metadata'].get('deletionTimestamp') and
                 any(c['name'] == 'doca-hbn' and c.get('ready')
                     for c in p.get('status', {}).get('containerStatuses', []))]
        configs = [dpu('exec', name, '-c', 'doca-hbn', '--', 'vtysh', '-c',
                       'show running-config') for name in names]
        settings = combine(configs)
        stack_file = os.environ.get('NICO_LOCAL_STACK_FILE', str(EXAMPLE / 'output/stack.yaml'))
        check_leases(settings, uplink.stack_leases(stack_file))
        # The ToR image owns EVPN discovery and all VNI forwarding contexts and
        # reconciles them on a timer; start it now rather than on the next tick.
        guest('tor', 'systemctl start nico-local-evpn-gateway.service\n')
    except (OSError, ValueError, KeyError, TypeError, uplink.yaml.YAMLError,
            subprocess.SubprocessError) as error:
        detail = error.stderr if isinstance(error, subprocess.CalledProcessError) else str(error)
        print(f'cannot configure admin service gateway\n  system error: {detail}', file=sys.stderr)
        return 1
    print(f"Admin VNI {settings['vni']} routes the {len(settings['prefixes'])} stack host leases; "
          "control-plane return routes were installed with the transit.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
