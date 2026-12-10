#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Serve the control-plane clock on the BMC network and configure NICo."""
import json
import os
import re
import subprocess
import tomllib

ADDRESS = '192.168.50.253'
IMAGE = 'docker.io/dockurr/chrony@sha256:f584829f268b26b26b351000b60aa7c3507933873b6a6d77ffe9dcabcfdc7025'


def update_site_config(name, text):
    parsed = tomllib.loads(text)
    current = parsed.get('ntp_servers', [])
    if current == [ADDRESS]:
        return text
    if current:
        raise ValueError(f'{name} already has different NTP servers: {current}')
    if 'ntp_servers' in parsed:
        text, count = re.subn(r'(?m)^ntp_servers\s*=\s*\[\s*\]\s*$',
                              f'ntp_servers = ["{ADDRESS}"]', text, count=1)
        if count != 1:
            raise ValueError(f'cannot update NTP servers in {name}')
        return text
    return f'ntp_servers = ["{ADDRESS}"]\n' + text


def main():
    kubectl = os.environ.get('KUBECTL_BIN', '/snap/microk8s/current/kubectl')
    kubeconfig = os.environ.get('KUBECONFIG', '/var/snap/microk8s/current/credentials/client.config')
    cmd = [kubectl, '--kubeconfig', kubeconfig, '-n', 'nico-system']
    def kube(*args, input=None):
        return subprocess.run(cmd + list(args), input=input, text=True, check=True, capture_output=True).stdout
    attachment = 'vm-oob' if os.environ.get('NICO_OOB_MAC') else 'vm-bmc-admin'
    deployment = {
        'apiVersion': 'apps/v1', 'kind': 'Deployment',
        'metadata': {'name': 'nico-local-bmc-time', 'namespace': 'nico-system'},
        'spec': {'replicas': 1, 'strategy': {'type': 'Recreate'},
                 'selector': {'matchLabels': {'app': 'nico-local-bmc-time'}},
                 'template': {'metadata': {'labels': {'app': 'nico-local-bmc-time'},
                     'annotations': {'k8s.v1.cni.cncf.io/networks': json.dumps([
                         {'name': attachment, 'interface': 'bmc-time', 'ips': [ADDRESS + '/24']}])}},
                     'spec': {'containers': [{'name': 'chrony', 'image': IMAGE,
                         'command': ['chronyd', '-d', '-x', '-f', '/dev/null',
                                     'local stratum 10', 'allow 192.168.50.0/24',
                                     'bindaddress ' + ADDRESS, 'cmdport 0']}]}}}}
    kube('apply', '-f', '-', input=json.dumps(deployment))
    kube('rollout', 'status', 'deployment/nico-local-bmc-time', '--timeout=5m')
    config = json.loads(kube('get', 'configmap/nico-api-site-config-files', '-o', 'json'))
    updates = {}
    for name, text in config['data'].items():
        updated = update_site_config(name, text)
        if updated != text:
            updates[name] = updated
    if updates:
        kube('patch', 'configmap/nico-api-site-config-files', '--type=merge',
             '-p', json.dumps({'data': updates}))
        kube('rollout', 'restart', 'deployment/nico-api')
        kube('rollout', 'status', 'deployment/nico-api', '--timeout=10m')
    print('BMC NTP service and NICo site configuration are ready')


if __name__ == '__main__':
    main()
