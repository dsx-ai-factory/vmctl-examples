#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Add the port-forward DNS name without replacing the cluster's certificate identity."""
import copy
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import yaml


def command(args):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE)


def certificate_sans(path):
    output = command(['openssl', 'x509', '-in', str(path), '-noout', '-ext', 'subjectAltName'])
    names = set()
    for entry in ''.join(output.splitlines()[1:]).split(','):
        entry = entry.strip()
        if entry.startswith('DNS:'):
            names.add(entry[4:])
        elif entry.startswith('IP Address:'):
            names.add(str(ipaddress.ip_address(entry[11:])))
        elif entry:
            raise RuntimeError('Unsupported API certificate SAN type; certificate was not changed')
    if not names:
        raise RuntimeError('API certificate has no DNS or IP SANs')
    return names


def certificate_configuration(cluster, manifest, names, pki):
    cluster = copy.deepcopy(cluster)
    if cluster.get('kind') != 'ClusterConfiguration' or not cluster.get('apiVersion', '').startswith('kubeadm.k8s.io/'):
        raise RuntimeError('kubeadm-config does not contain a ClusterConfiguration')
    # Never regenerate from kubeadm defaults: retain the actual service CIDR,
    # DNS domain, endpoint, Kubernetes version, and any configured extra SANs.
    if not cluster.get('networking', {}).get('serviceSubnet') or not cluster.get('kubernetesVersion'):
        raise RuntimeError('kubeadm-config is missing the cluster service subnet or version')
    api = next(c for c in manifest['spec']['containers'] if c['name'] == 'kube-apiserver')
    flags = dict(arg[2:].split('=', 1) for arg in api['command']
                 if arg.startswith('--') and '=' in arg)
    address = str(ipaddress.ip_address(flags['advertise-address']))
    port = int(flags.get('secure-port', '6443'))
    api_config = cluster.setdefault('apiServer', {})
    api_config['certSANs'] = sorted(set(api_config.get('certSANs', [])) | names | {'localhost'})
    cluster['certificatesDir'] = str(pki)
    init = {'apiVersion': cluster['apiVersion'], 'kind': 'InitConfiguration',
            'localAPIEndpoint': {'advertiseAddress': address, 'bindPort': port}}
    return init, cluster


def replace_file(source, target):
    # Kubelet ignores dot-prefixed entries in its static-manifest directory.
    temporary = target.with_name('.' + target.name + '.rshim-tmp')
    try:
        shutil.copy2(source, temporary)
        with temporary.open('rb') as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def wait_ready(kubectl, localhost=True):
    args = [*kubectl]
    if localhost:
        args += ['--server=https://127.0.0.1:6443', '--tls-server-name=localhost']
    for _ in range(60):
        try:
            if command([*args, 'get', '--raw=/readyz']).strip() == 'ok':
                return
        except subprocess.CalledProcessError:
            pass
        time.sleep(2)
    raise RuntimeError('DPU API did not become ready after certificate configuration')


def configure(root=Path('/etc/kubernetes')):
    kubectl = ['kubectl', '--kubeconfig=' + str(root / 'admin.conf'), '--request-timeout=3s']
    cert, key = root / 'pki/apiserver.crt', root / 'pki/apiserver.key'
    names = certificate_sans(cert)
    if 'localhost' in names:
        wait_ready(kubectl)
        return
    configmap = json.loads(command([*kubectl, '-n', 'kube-system', 'get', 'configmap', 'kubeadm-config', '-o', 'json']))
    original_cluster = yaml.safe_load(configmap['data']['ClusterConfiguration'])
    manifest_path = root / 'manifests/kube-apiserver.yaml'
    manifest = yaml.safe_load(manifest_path.read_text())
    with tempfile.TemporaryDirectory(prefix='rshim-apiserver-', dir=root) as temporary:
        stage = Path(temporary)
        pki = stage / 'pki'
        pki.mkdir(mode=0o700)
        for name in ('ca.crt', 'ca.key'):
            shutil.copy2(root / 'pki' / name, pki / name)
        init, cluster = certificate_configuration(original_cluster, manifest, names, pki)
        config = stage / 'kubeadm.yaml'
        config.write_text(yaml.safe_dump_all([init, cluster], sort_keys=False))
        command(['kubeadm', 'init', 'phase', 'certs', 'apiserver', '--config', str(config)])
        if not set(cluster['apiServer']['certSANs']).issubset(certificate_sans(pki / 'apiserver.crt')):
            raise RuntimeError('Generated API certificate lost existing SANs; certificate was not changed')
        command(['openssl', 'verify', '-CAfile', str(root / 'pki/ca.crt'), str(pki / 'apiserver.crt')])
        public_cert = command(['openssl', 'x509', '-in', str(pki / 'apiserver.crt'), '-pubkey', '-noout'])
        public_key = command(['openssl', 'pkey', '-in', str(pki / 'apiserver.key'), '-pubout'])
        if public_cert != public_key:
            raise RuntimeError('Generated API certificate and key do not match')
        for path in (cert, key, manifest_path):
            shutil.copy2(path, stage / (path.name + '.before'))
        updated = copy.deepcopy(manifest)
        updated['metadata'].setdefault('annotations', {})['vmctl.test/api-certificate'] = hashlib.sha256((pki / 'apiserver.crt').read_bytes()).hexdigest()
        staged_manifest = stage / 'manifest.yaml'
        staged_manifest.write_text(yaml.safe_dump(updated, sort_keys=False))
        staged_manifest.chmod(manifest_path.stat().st_mode & 0o777)
        try:
            replace_file(pki / 'apiserver.key', key)
            replace_file(pki / 'apiserver.crt', cert)
            replace_file(staged_manifest, manifest_path)
            wait_ready(kubectl)
        except Exception:
            # The old API process can continue using its loaded certificate.
            # Restore both files and its original static-pod manifest on any
            # replacement/readiness failure, including errors before restart.
            for path in (key, cert, manifest_path):
                replace_file(stage / (path.name + '.before'), path)
            wait_ready(kubectl, localhost=False)
            raise


if __name__ == '__main__':
    os.umask(0o077)
    configure()
