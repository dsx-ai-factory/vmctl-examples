#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Configure an unenrolled controller through Kubernetes configuration APIs."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import tomllib

HERE = Path(__file__).resolve().parent
KUBE = ['/snap/bin/microk8s', 'kubectl']
DPA_VNI_POOL = '''
[pools.dpa-vni]
type = "integer"
[[pools.dpa-vni.ranges]]
start = "1024600"
end = "1024699"
'''


def ensure_dpa_pool(config):
    """Supply the lab's Spectrum-X pool without replacing an existing pool."""
    if 'dpa-vni' in tomllib.loads(config).get('pools', {}):
        return config
    return config.rstrip() + '\n' + DPA_VNI_POOL


def merge_site(original, fragment):
    """Replace only the example-owned tables; retain all unrelated settings."""
    original = ensure_dpa_pool(original)
    policy = tomllib.loads(fragment)['dpf']['deployment_scoped_service_interfaces']
    if policy is not True:
        raise ValueError('ASTRA requires deployment-scoped service interfaces')
    # The source file's license header is not a table. Avoid accumulating it
    # in the preceding unrelated table when configuration is applied again.
    fragment = fragment[fragment.index('[ewethers_config]'):]
    lines, keep = [], True
    in_dpf, seen_dpf = False, False
    for line in original.splitlines(keepends=True):
        match = re.match(r'^\s*\[([^\[\]]+)\]\s*(?:#.*)?$', line)
        if match:
            table = match[1]
            in_dpf = table == 'dpf'
            if in_dpf:
                seen_dpf = True
                lines.extend([line, 'deployment_scoped_service_interfaces = true\n'])
                keep = True
                continue
            keep = not (table == 'ewethers_config' or table.startswith('ewethers_config.')
                        or table == 'dpf.deployments.bf4_astra'
                        or table.startswith('dpf.deployments.bf4_astra.')
                        or table == 'vmaas_config.bridging'
                        or table.startswith('vmaas_config.bridging.'))
        if in_dpf and re.match(r'^\s*deployment_scoped_service_interfaces\s*=', line):
            continue
        if keep:
            lines.append(line)
    if not seen_dpf:
        lines.append('\n[dpf]\ndeployment_scoped_service_interfaces = true\n')
    merged = ''.join(lines).rstrip() + '\n\n' + fragment
    tomllib.loads(merged)
    return merged


def kube(*args, data=None):
    deadline = time.monotonic() + 120
    command = KUBE + list(args)
    if args and args[0] in ('get', 'apply', 'patch'):
        command = KUBE + ['--request-timeout=20s'] + list(args)
    payload = json.dumps(data) if data is not None else None
    while True:
        result = subprocess.run(command, text=True, input=payload,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # Updating the lab topology can briefly restart the local API server.
        # Retry this transport failure only; admission/configuration errors
        # (including immutable DPUFlavor protection) must remain terminal.
        refused = re.search(r'(?:connect: connection refused|the connection to the server [^\n]* was refused)',
                            result.stderr, re.IGNORECASE)
        if (result.returncode and refused
                and time.monotonic() < deadline):
            time.sleep(2)
            continue
        if result.stderr:
            sys.stderr.write(result.stderr)
        result.check_returncode()
        return result.stdout


def configure(before_api_start=False):
    if before_api_start:
        deployment = json.loads(kube('get', 'deployment/nico-api', '-n', 'nico-system', '-o', 'json'))
        if deployment.get('spec', {}).get('replicas', 1) != 0:
            raise ValueError('ASTRA boot configuration requires Nico API scaled to zero')
    else:
        # Image construction must not modify a live enrolled fleet.
        hardware = json.loads(kube('get', 'dpus,dpudevices,dpunodes', '-n',
                                  'dpf-operator-system', '-o', 'json'))
        if hardware['items']:
            raise ValueError('ASTRA controller image must be built before hardware enrollment')
    for name, key, path in [('ra2.2-runtime', 'RA2.2-runtime.yaml', 'RA2.2-runtime.yaml'),
                            ('extra-script-pre-ovs-bf4-astra', 'script', 'pre-ovs.sh')]:
        kube('apply', '-f', '-', data={'apiVersion': 'v1', 'kind': 'ConfigMap',
             'metadata': {'name': name, 'namespace': 'dpf-operator-system'},
             'data': {key: (HERE / path).read_text()}})
    cm_name = 'nico-api-site-config-files'
    cm = json.loads(kube('get', 'configmap', cm_name, '-n', 'nico-system', '-o', 'json'))
    fragment = (HERE / 'site.toml').read_text()
    updated = {key: merge_site(value, fragment) for key, value in cm['data'].items()
               if key.endswith('site-config.toml')}
    if not updated:
        raise ValueError('No Nico site configuration found')
    kube('patch', 'configmap', cm_name, '-n', 'nico-system', '--type=merge',
         '--patch-file=/dev/stdin', data={'data': updated})
    operators = json.loads(kube('get', 'dpfoperatorconfigs', '-n', 'dpf-operator-system', '-o', 'json'))
    if len(operators['items']) != 1:
        raise ValueError('Expected exactly one DPFOperatorConfig')
    kube('patch', 'dpfoperatorconfig', operators['items'][0]['metadata']['name'],
         '-n', 'dpf-operator-system', '--type=merge', '--patch-file=/dev/stdin',
         data={'spec': {'coreDNS': {'upstreamNameservers': '192.168.51.206'},
                       'networking': {'highSpeedMTU': 9216}, 'provisioningController': {
             'controller': {'resources': {'limits': {'cpu': '2', 'memory': '4Gi'},
                                         'requests': {'cpu': '1', 'memory': '1Gi'}}}}}})
    # DHCP's next-server is a protocol setting, not a host firmware workaround.
    cms = json.loads(kube('get', 'configmaps', '-n', 'nico-system', '-o', 'json'))
    configured = 0
    for cm in cms['items']:
        for key, value in cm.get('data', {}).items():
            if key != 'kea_config.json':
                continue
            kea = json.loads(value)
            kea['Dhcp4']['next-server'] = '192.168.51.201'
            kube('patch', 'configmap', cm['metadata']['name'], '-n', 'nico-system',
                 '--type=merge', '--patch-file=/dev/stdin',
                 data={'data': {key: json.dumps(kea)}})
            configured += 1
    if configured != 1:
        raise ValueError(f'Expected one DHCP configuration, found {configured}')
    if not before_api_start:
        kube('rollout', 'restart', 'deployment/nico-api', '-n', 'nico-system')
        kube('rollout', 'status', 'deployment/nico-api', '-n', 'nico-system', '--timeout=15m')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--before-api-start', action='store_true')
    configure(parser.parse_args().before_api_start)
