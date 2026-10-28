#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Exercise certificate generation and rollback using real public X.509 tools."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('api_certificate', HERE / 'api-certificate.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def openssl(*args):
    return subprocess.check_output(['openssl', *map(str, args)], text=True, stderr=subprocess.PIPE)


def issue(pki, names):
    openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=kube-apiserver',
            '-keyout', pki / 'apiserver.key', '-out', pki / 'server.csr')
    extensions = pki / 'extensions'
    import ipaddress
    entries = []
    for name in names:
        try:
            ipaddress.ip_address(name)
            entries.append('IP:' + name)
        except ValueError:
            entries.append('DNS:' + name)
    extensions.write_text('subjectAltName=' + ','.join(entries) + '\n')
    openssl('x509', '-req', '-in', pki / 'server.csr', '-CA', pki / 'ca.crt',
            '-CAkey', pki / 'ca.key', '-set_serial', '42', '-days', '365',
            '-extfile', extensions, '-out', pki / 'apiserver.crt')


class CertificateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory()
        cls.pki = Path(cls.fixture.name)
        openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '365',
                '-subj', '/CN=unit-test-ca', '-addext', 'basicConstraints=critical,CA:TRUE',
                '-keyout', cls.pki / 'ca.key', '-out', cls.pki / 'ca.crt')
        cls.names = {'custom-api.example', 'kubernetes.default.svc.example',
                     '192.168.50.11', '10.199.0.1', 'fd00::1'}
        issue(cls.pki, cls.names)

    @classmethod
    def tearDownClass(cls):
        cls.fixture.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        shutil.copytree(self.pki, self.root / 'pki')
        (self.root / 'manifests').mkdir()
        self.manifest = {'metadata': {'name': 'kube-apiserver', 'annotations': {'keep': 'value'}},
                         'spec': {'containers': [{'name': 'kube-apiserver', 'command': [
                             'kube-apiserver', '--advertise-address=192.168.50.11', '--secure-port=7443']} ]}}
        (self.root / 'manifests/kube-apiserver.yaml').write_text(yaml.safe_dump(self.manifest))
        self.cluster = {'apiVersion': 'kubeadm.k8s.io/v1beta4', 'kind': 'ClusterConfiguration',
                        'kubernetesVersion': 'v1.34.0', 'controlPlaneEndpoint': 'custom-api.example:7443',
                        'networking': {'serviceSubnet': '10.199.0.0/16', 'dnsDomain': 'example'},
                        'apiServer': {'certSANs': ['configured-extra.example'], 'extraArgs': [{'name': 'audit-log-path', 'value': '/var/log/audit'}]}}
        self.before = {p: (self.root / p).read_bytes() for p in (
            'pki/ca.crt', 'pki/ca.key', 'pki/apiserver.crt', 'pki/apiserver.key', 'manifests/kube-apiserver.yaml')}
        self.real_command = module.command
        self.config = None
        self.generation_error = False
        self.drop_sans = False

    def command(self, args):
        if args[0] == 'kubectl':
            self.assertIn('kubeadm-config', args)
            return json.dumps({'data': {'ClusterConfiguration': yaml.safe_dump(self.cluster)}})
        if args[0] == 'kubeadm':
            self.assertEqual(args[1:5], ['init', 'phase', 'certs', 'apiserver'])
            self.assertIn('--config', args)
            self.assert_original()
            if self.generation_error:
                raise subprocess.CalledProcessError(1, args)
            self.config = list(yaml.safe_load_all(Path(args[-1]).read_text()))
            staged = self.config[1]
            names = ['localhost'] if self.drop_sans else staged['apiServer']['certSANs']
            issue(Path(staged['certificatesDir']), names)
            return ''
        return self.real_command(args)

    def assert_original(self):
        for path, contents in self.before.items():
            self.assertEqual((self.root / path).read_bytes(), contents, path)

    def test_rotation_retains_sans_config_and_ca(self):
        with patch.object(module, 'command', self.command), patch.object(module, 'wait_ready'):
            module.configure(self.root)
        init, cluster = self.config
        self.assertEqual(init['localAPIEndpoint'], {'advertiseAddress': '192.168.50.11', 'bindPort': 7443})
        for key in ('networking', 'kubernetesVersion', 'controlPlaneEndpoint'):
            self.assertEqual(cluster[key], self.cluster[key])
        self.assertEqual(cluster['apiServer']['extraArgs'], self.cluster['apiServer']['extraArgs'])
        self.assertEqual(module.certificate_sans(self.root / 'pki/apiserver.crt'),
                         self.names | {'localhost', 'configured-extra.example'})
        for path in ('pki/ca.crt', 'pki/ca.key'):
            self.assertEqual((self.root / path).read_bytes(), self.before[path])
        self.assertFalse(list(self.root.glob('rshim-apiserver-*')))

    def test_failed_generation_leaves_original_live_pair(self):
        self.generation_error = True
        with patch.object(module, 'command', self.command), self.assertRaises(subprocess.CalledProcessError):
            module.configure(self.root)
        self.assert_original()

    def test_missing_existing_san_rejects_generated_certificate(self):
        self.drop_sans = True
        with patch.object(module, 'command', self.command), self.assertRaisesRegex(RuntimeError, 'lost existing SANs'):
            module.configure(self.root)
        self.assert_original()

    def test_readiness_failure_restores_cert_key_and_manifest(self):
        with patch.object(module, 'command', self.command), patch.object(
                module, 'wait_ready', side_effect=[RuntimeError('not ready'), None]) as ready:
            with self.assertRaisesRegex(RuntimeError, 'not ready'):
                module.configure(self.root)
        self.assert_original()
        self.assertEqual(ready.call_args.kwargs, {'localhost': False})

    def test_manifest_staging_is_hidden_from_kubelet(self):
        source = self.root / 'new-manifest.yaml'
        source.write_text('replacement')
        target = self.root / 'manifests/kube-apiserver.yaml'
        replace = module.os.replace

        def observed_replace(staged, destination):
            self.assertTrue(staged.name.startswith('.'))
            self.assertEqual([p.name for p in target.parent.iterdir() if not p.name.startswith('.')],
                             ['kube-apiserver.yaml'])
            replace(staged, destination)

        with patch.object(module.os, 'replace', observed_replace):
            module.replace_file(source, target)
        self.assertEqual(target.read_text(), 'replacement')


if __name__ == '__main__':
    unittest.main()
