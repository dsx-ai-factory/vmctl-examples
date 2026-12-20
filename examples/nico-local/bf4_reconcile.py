#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Keep the mixed lab's BF4 settings across NICo API restarts."""
import json
import subprocess
import sys

OWNER = 'dpudeployment/nico-bf4-generic'
DTS = 'dpuservicetemplate/dts-bf4generic'
UPLINK_MTU = 9000


def uplinks(switches):
    found = {}
    for index, switch in enumerate(switches):
        ports = switch['ports']
        for name in ('p0', 'p1'):
            if not any(p.get('serviceInterface', {}).get('matchLabels', {}).get('interface') == name
                       for p in ports):
                continue
            if (name in found or len(ports) != 2 or
                    not any(p.get('service', {}).get('name') == 'doca-hbn' and
                            p['service'].get('interface') == name + '_if' for p in ports)):
                raise ValueError(f'Unexpected BF4 service chain for {name}')
            found[name] = index
    if len(set(found.values())) != 2:
        raise ValueError('Expected two independent BF4 HBN uplinks')
    return found


def desired(owner, flavor):
    spec = owner['spec']
    current = spec['dpus']['flavor']
    if current != flavor and not current.startswith(flavor + '-'):
        raise ValueError(f'Unexpected BF4 flavor {current}')
    changes = []
    if current != flavor:
        changes.append(('/spec/dpus/flavor', flavor))
    switches = spec['serviceChains']['switches']
    for index in uplinks(switches).values():
        if switches[index].get('serviceMTU') != UPLINK_MTU:
            changes.append((f'/spec/serviceChains/switches/{index}/serviceMTU', UPLINK_MTU))
    return changes


def reconcile(namespace, flavor):
    def kube(*args):
        return json.loads(subprocess.check_output(
            ['/usr/local/bin/kubectl', '-n', namespace, '--request-timeout=15s', *args, '-o', 'json']))

    def update(resource, obj, changes):
        if not changes:
            return
        patch = [dict(op='test', path='/metadata/resourceVersion', value=obj['metadata']['resourceVersion'])]
        patch.extend(dict(op='add', path=path, value=value) for path, value in changes)
        kube('patch', resource, '--type=json', '-p', json.dumps(patch))
        print(f'Updated {resource}: {changes}')

    def version(obj):
        return obj['spec']['helmChart']['source']['version']

    # Restore the intended flavor before unblocking deployment prerequisites.
    owner = kube('get', OWNER)
    update(OWNER, owner, desired(owner, flavor))
    template = kube('get', DTS)
    expected = version(kube('get', 'dpuservicetemplate/dts'))
    if version(template) != expected:
        update(DTS, template, [('/spec/helmChart/source/version', expected)])


if __name__ == '__main__':
    reconcile(*sys.argv[1:])
