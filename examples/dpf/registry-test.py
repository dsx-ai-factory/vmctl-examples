#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Validate disposable registry trust and offline deployment image staging."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = Path(__file__).parent


class RegistryCertificateTest(unittest.TestCase):
    def run_helper(self, root):
        return subprocess.run(['bash', str(HERE / 'registry-certificate.sh'), str(root)],
                              capture_output=True, text=True, timeout=20)

    def certificate(self, root, days=365, address='192.168.50.10'):
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', str(days),
                        '-subj', '/CN=fixture', '-addext', 'subjectAltName=IP:' + address,
                        '-addext', 'basicConstraints=critical,CA:TRUE',
                        '-keyout', str(root / 'server.key'), '-out', str(root / 'server.crt')],
                       check=True, capture_output=True)

    def test_new_certificate_outlives_seven_days_and_is_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.run_helper(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            subprocess.run(['openssl', 'x509', '-in', str(root / 'server.crt'), '-noout',
                            '-checkend', str(30 * 86400)], check=True, capture_output=True)
            before = [(root / name).read_bytes() for name in ('server.crt', 'server.key')]
            self.assertEqual(self.run_helper(root).returncode, 0)
            self.assertEqual([(root / name).read_bytes() for name in ('server.crt', 'server.key')], before)

    def test_expiring_certificate_fails_without_changing_embedded_trust(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.certificate(root, days=1)
            before = (root / 'server.crt').read_bytes()
            result = self.run_helper(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Existing trust was not rotated', result.stderr)
            self.assertEqual((root / 'server.crt').read_bytes(), before)

    def test_wrong_registry_address_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.certificate(root, address='192.0.2.1')
            self.assertNotEqual(self.run_helper(root).returncode, 0)

    def test_incomplete_pair_is_not_regenerated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'server.crt').write_text('existing certificate')
            self.assertNotEqual(self.run_helper(root).returncode, 0)
            self.assertFalse((root / 'server.key').exists())


class RegistryImagesTest(unittest.TestCase):
    def install(self, root, missing_forwarder=False):
        tools = root / 'bin'
        tools.mkdir()
        for path in ('tmp', 'share', 'cacerts', 'images'):
            (root / path).mkdir()
        (root / 'images/images.tar').write_text('staged fixture')
        digest = hashlib.sha256((root / 'images/images.tar').read_bytes()).hexdigest()
        (root / 'images/SHA256SUMS').write_text(digest + '  images.tar\n')
        (root / 'share/versions.env').write_text('DPF_VERSION=v26.4.0\n')
        chart = root / 'share/source/doca-platform-26.4.0/dpuservices/dummydpuservice/chart'
        chart.mkdir(parents=True)
        (chart / 'values.yaml').write_text('image: {}\n')
        stub = '''#!/usr/bin/env python3
import json,os,pathlib,shutil,subprocess,sys
root=pathlib.Path(os.environ['GUEST_ROOT']);name=pathlib.Path(sys.argv[0]).name;args=sys.argv[1:]
def event(value):
 with (root/'events.jsonl').open('a') as out:out.write(json.dumps(value)+'\\n')
if name=='vm':
 if args[0]=='cp':shutil.copyfile(args[1],root/'tmp'/pathlib.Path(args[2].split(':',1)[1]).name)
 elif args[0]=='shell':
  script=sys.stdin.read()
  for old,new in [('/usr/local/share/ca-certificates',str(root/'cacerts')),('/usr/share/dpf',str(root/'share')),('/var/lib/dpf',str(root/'data')),('/tmp/rshim-',str(root/'tmp/rshim-'))]:script=script.replace(old,new)
  sys.exit(subprocess.run(['bash','-se'],input=script,text=True).returncode)
else:
 event([name,*args])
 if name=='ctr' and args[2:]==['images','ls','-q']:
  print('docker.io/library/registry:2.8.3')
  if os.environ.get('MISSING_FORWARDER')!='1':print('docker.io/alpine/socat:1.8.0.3')
 if name=='kubectl' and args==['apply','-f','-']:
  text=sys.stdin.read()
  if 'name: rshim-test-registry' in text:(root/'registry-deployment.yaml').write_text(text)
'''
        for name in ('vm', 'ctr', 'kubectl', 'helm', 'curl', 'update-ca-certificates'):
            path = tools / name
            path.write_text(stub)
            path.chmod(0o755)
        env = {**os.environ, 'PATH': os.pathsep.join([str(tools), str(Path(sys.executable).parent), os.environ['PATH']]),
               'GUEST_ROOT': str(root), 'MISSING_FORWARDER': '1' if missing_forwarder else '0'}
        return subprocess.run(['bash', str(HERE / 'install-registry.sh'), str(root / 'images')],
                              env=env, capture_output=True, text=True, timeout=30)

    def test_registry_bootstraps_from_archive_before_forwarder_is_mirrored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.install(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            events = [json.loads(line) for line in (root / 'events.jsonl').read_text().splitlines()]
            imported = next(i for i, event in enumerate(events) if event[:5] == ['ctr', '-n', 'k8s.io', 'images', 'import'])
            applied = events.index(['kubectl', 'apply', '-f', '-'])
            self.assertLess(imported, applied)
            pod = yaml.safe_load((root / 'registry-deployment.yaml').read_text())['spec']['template']['spec']
            self.assertEqual(pod['containers'][0]['image'], 'docker.io/library/registry:2.8.3')
            self.assertEqual(pod['containers'][0]['imagePullPolicy'], 'Never')
            pushed = [event[-1] for event in events if event[:5] == ['ctr', '-n', 'k8s.io', 'images', 'push']]
            self.assertIn('192.168.50.10:5000/rshim-tests/api-forwarder:1.8.0.3', pushed)

    def test_old_archive_fails_before_registry_deployment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.install(root, missing_forwarder=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('rebuild it with test-configs/build-images.sh', result.stderr)
            self.assertFalse((root / 'registry-deployment.yaml').exists())

    def test_build_archive_stages_infrastructure_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tools = root / 'bin'
            tools.mkdir()
            runner = root / 'runner'
            (runner / 'source').mkdir(parents=True)
            version = next(line.split('=', 1)[1] for line in (HERE / 'versions.env').read_text().splitlines()
                           if line.startswith('DPF_VERSION='))
            (runner / 'version').write_text(version + '\n')
            for name, body in {
                'uname': '#!/bin/sh\necho aarch64\n',
                'go': '#!/bin/sh\nexit 0\n',
                'docker': '''#!/usr/bin/env python3
import json,os,pathlib,sys
with open(os.environ['DOCKER_COMMANDS'],'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')
if sys.argv[1]=='save': pathlib.Path(sys.argv[3]).write_text(json.dumps(sys.argv[4:]))
''',
            }.items():
                path = tools / name
                path.write_text(body)
                path.chmod(0o755)
            env = {**os.environ, 'PATH': str(tools) + os.pathsep + os.environ['PATH'],
                   'DOCKER_COMMANDS': str(root / 'commands.jsonl')}
            result = subprocess.run(['bash', str(HERE / 'test-configs/build-images.sh'), str(runner), str(root / 'images')],
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            saved = set(json.loads((root / 'images/images.tar').read_text()))
            required = {'docker.io/library/registry:2.8.3', 'docker.io/alpine/socat:1.8.0.3'}
            self.assertTrue(required.issubset(saved), saved)
            commands = [json.loads(line) for line in (root / 'commands.jsonl').read_text().splitlines()]
            for image in required:
                self.assertIn(['pull', '--platform', 'linux/arm64', image], commands)
            deployment = list(yaml.safe_load_all((HERE / 'api-forwarder.yaml').read_text()))[1]
            image = deployment['spec']['template']['spec']['containers'][0]['image']
            self.assertEqual(image, '192.168.50.10:5000/rshim-tests/api-forwarder:1.8.0.3')


if __name__ == '__main__':
    unittest.main()
