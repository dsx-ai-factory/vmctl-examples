#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Configure the additional NICo deployment before registering mixed machines."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
PROFILE = HERE / 'rshim'
PSID = 'MT_0000001875'


def source(name, suffix):
    value = os.environ.get(name, '')
    url = urlsplit(value)
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username is not None
            or url.query or url.fragment or not url.path.endswith(suffix)):
        raise ValueError(f'Set {name} to a reachable {suffix} URL without credentials or query parameters')
    return value


def configure(text, name, iso, bundle):
    deployments = tomllib.loads(text).get('dpf', {}).get('deployments', {})
    if 'bf3' not in deployments:
        return text
    section = f"""
[dpf.deployments.bf4_generic]
flavor_name = "{name}"
deployment_name = "nico-bf4-generic"
node_label_key = "carbide.nvidia.com/bf4"
[dpf.deployments.bf4_generic.bluefield_software]
os_iso = {json.dumps(iso)}
[dpf.deployments.bf4_generic.bluefield_software.pldm_fw_bundle]
{PSID} = {json.dumps(bundle)}
"""
    if 'bf4_generic' in deployments:
        if deployments['bf4_generic'] != tomllib.loads(section)['dpf']['deployments']['bf4_generic']:
            raise ValueError('Existing BF4 deployment differs from the requested configuration')
        return text
    tomllib.loads(text + section)
    return text + section


def kube(*args, data=None):
    return subprocess.check_output(['bash', str(HERE / 'guest-kubectl.sh'), *args],
                                   input=json.dumps(data) if data else None, text=True)


def main():
    iso = source('NICO_LOCAL_BF4_OS_ISO', '.iso')
    bundle = source('NICO_LOCAL_BF4_FW_BUNDLE', '.fwpkg')
    if sys.argv[1:] == ['--check']:
        return
    key = subprocess.check_output([os.environ.get('VM_BIN', 'vm'), 'stack', 'identity',
                                   '--public', 'nico-local-dpf'], text=True)
    spec = runpy.run_path(str(PROFILE / 'prepare-flavor.py'))['prepare'](HERE.parents[1], bf4=True)
    runpy.run_path(str(PROFILE / 'authorize-flavor.py'))['authorize'](
        spec, key, (PROFILE / 'vsock-ssh.py').read_text(), bf4=True)
    name = 'nico-local-bf4-' + hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]
    site = 'configmap/nico-api-site-config-files'
    ns = ['-n', 'nico-system']
    current = json.loads(kube(*ns, 'get', site, '-o', 'json'))
    files = {k: configure(v, name, iso, bundle) for k, v in current['data'].items() if k.endswith('.toml')}
    if 'bf4_generic' not in tomllib.loads(files['nico-api-site-config.toml'])['dpf']['deployments']:
        raise ValueError('Expected the NICo BF3 deployment in the site configuration')
    dpf = ['-n', os.environ.get('NICO_LOCAL_DPF_NAMESPACE', 'dpf-operator-system')]
    kube(*dpf, 'apply', '-f', '-', data={'apiVersion': 'provisioning.dpu.nvidia.com/v1alpha1',
         'kind': 'DPUFlavor', 'metadata': {'name': name}, 'spec': spec})
    if any(current['data'][k] != v for k, v in files.items()):
        kube(*ns, 'patch', site, '--type=merge', '--patch-file=/dev/stdin',
             data={'metadata': {'resourceVersion': current['metadata']['resourceVersion']}, 'data': files})
        kube(*ns, 'rollout', 'restart', 'deployment/nico-api')
    kube(*ns, 'rollout', 'status', 'deployment/nico-api', '--timeout=15m')
    # NICo creates a stock flavor with a generated suffix and a legacy DTS
    # version. Select the lab flavor and the chart already resolved for BF3.
    template = 'dpuservicetemplate/dts-bf4generic'
    owner = 'dpudeployment/nico-bf4-generic'
    for resource in (template, owner):
        kube(*dpf, 'wait', resource, '--for=create', '--timeout=5m')
    source_chart = json.loads(kube(*dpf, 'get', 'dpuservicetemplate/dts', '-o', 'json'))
    version = source_chart['spec']['helmChart']['source']['version']
    kube(*dpf, 'patch', template, '--type=merge', '--patch-file=/dev/stdin',
         data={'spec': {'helmChart': {'source': {'version': version}}}})
    kube(*dpf, 'patch', owner, '--type=merge', '--patch-file=/dev/stdin',
         data={'spec': {'dpus': {'flavor': name}}})
    target = 'dpuset/nico-bf4-generic-default'
    kube(*dpf, 'wait', target, '--for=create', '--timeout=5m')
    kube(*dpf, 'wait', target, '--for=jsonpath={.spec.dpuTemplate.spec.dpuFlavor}=' + name, '--timeout=5m')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f'Cannot configure BF4 deployment: {error}')
