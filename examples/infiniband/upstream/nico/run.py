#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Qualify an authored read-only caller of unchanged NICo discovery on both IB guests."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import platform
import re
import signal
import sys
import tarfile

HERE = Path(__file__).resolve().parent
UPSTREAM = HERE.parent
sys.path.insert(0, str(UPSTREAM))
spec = importlib.util.spec_from_file_location('ib_nico_upstream_base', UPSTREAM / 'run.py')
upstream = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upstream)
check_spec = importlib.util.spec_from_file_location('ib_nico_result_check', HERE / 'check-discovery.py')
checker = importlib.util.module_from_spec(check_spec)
check_spec.loader.exec_module(checker)

SCOPE = ('Authored read-only integration caller of unchanged pinned NICo discovery_ibs on both native IB guests, '
         'with pristine source/binary evidence and two unchanged upstream classifier cases; '
         'does not qualify Scout, registration, a controller, or a complete NICo deployment')
PROFILE = dict(schema_version=1, name='nico-discovery', scope=SCOPE,
               nico=[dict(machine=machine, id='discovery_ibs', timeout_seconds=45)
                     for machine in upstream.acceptance.MACHINES])


def expected_source_layout(input_cache=None):
    pins = json.loads((HERE / 'sources.json').read_text())
    inputs = input_cache or HERE / 'build/inputs'
    for source in pins['sources']:
        upstream.verify(inputs / source['file'], source['sha256'])
    files, links = {}, {}
    with tarfile.open(inputs / 'nico-source.tar.gz', 'r:gz') as archive:
        for member in archive:
            name = str(PurePosixPath(*PurePosixPath(member.name).parts[1:]))
            if member.isfile():
                with archive.extractfile(member) as stream:
                    files[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
            elif member.issym():
                links[name] = member.linkname
            elif member.islnk():
                raise ValueError('Unexpected hard link in pinned NICo source')
    return pins, dict(files=files, links=links)


def validate_classifier_log(text, identity):
    if re.findall(r'^test (\S+) \.\.\. ok$', text, re.MULTILINE) != [identity]:
        raise ValueError('Classifier log does not contain exactly the expected successful case')
    if len(re.findall(r'^test result: ok\. 1 passed; 0 failed; 0 ignored;', text, re.MULTILINE)) != 1:
        raise ValueError('Classifier log lacks exactly one complete passing summary')


VERIFY_SOURCE = '''import hashlib,json,os
from pathlib import Path
root=Path('/opt/upstream/nico/source')
expected=json.loads(Path('/tmp/ib-nico-expected-sources.json').read_text())
regular={str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and not p.is_symlink()}
links={str(p.relative_to(root)):os.readlink(p) for p in root.rglob('*') if p.is_symlink()}
assert regular==set(expected['files']), 'Unexpected or missing upstream source paths'
assert links==expected['links'], 'Upstream source symlinks changed'
actual={name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in sorted(regular)}
assert actual==expected['files'], 'Upstream source content changed'
print(json.dumps(dict(verified_files=len(actual), verified_symlinks=len(links),
    manifest_sha256=hashlib.sha256(json.dumps(expected,sort_keys=True,separators=(',',':')).encode()).hexdigest())))
'''


class NicoDiscovery(upstream.Upstream):
    def __init__(self, output, vm, image, input_cache=None):
        super().__init__(output, vm, PROFILE, ['nico'], image)
        self.input_cache = input_cache
        self.report.update(kind='nico-authored-discovery-integration', coverage=SCOPE)

    def identities(self):
        super().identities()
        pins, expected = expected_source_layout(self.input_cache)
        evidence = self.output / 'expected-nico-sources.json'
        evidence.write_text(json.dumps(expected, indent=2) + '\n')
        expected_digest = hashlib.sha256(json.dumps(expected, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        result = self.report['nico_provenance'] = dict(source_pins=pins, guests={}, build_classifiers=[])
        for machine in upstream.acceptance.MACHINES:
            self.vm_command(machine + '-nico-expected-sources', 'cp', str(evidence), machine + ':/tmp/ib-nico-expected-sources.json')
            proof = json.loads(self.shell(machine, machine + '-nico-pristine-sources', 'python3', '-c', VERIFY_SOURCE, timeout=120))
            if proof != dict(verified_files=len(expected['files']), verified_symlinks=len(expected['links']), manifest_sha256=expected_digest):
                raise ValueError('NICo source verification summary does not match the archive')
            observed_pins = json.loads(self.shell(machine, machine + '-nico-source-pins', 'cat', '/opt/upstream/nico/nico-sources.json'))
            if observed_pins != pins:
                raise ValueError('Image NICo provenance differs from the pinned source/toolchain inputs')
            self.shell(machine, machine + '-nico-binary-manifest-verify', 'sha256sum', '-c', '/opt/upstream/nico/build-records/artifacts.sha256')
            manifest = self.shell(machine, machine + '-nico-binary-manifest', 'cat', '/opt/upstream/nico/build-records/artifacts.sha256')
            hashes = {}
            for line in manifest.splitlines():
                match = re.fullmatch(r'([0-9a-f]{64})  (\S+)', line)
                if not match or match[2] in hashes:
                    raise ValueError('Malformed or duplicate NICo artifact hash entry')
                hashes[match[2]] = match[1]
            exact_paths = {'/opt/upstream/nico/bin/ib-discovery', '/opt/upstream/nico/discovery.rs',
                           '/opt/upstream/nico/check-discovery.py', '/opt/upstream/nico/source/Cargo.lock'}
            if set(hashes) != exact_paths:
                raise ValueError('NICo artifact manifest is missing or adding unexpected paths')
            for name in ('discovery.rs', 'check-discovery.py'):
                if hashes['/opt/upstream/nico/' + name] != hashlib.sha256((HERE / name).read_bytes()).hexdigest():
                    raise ValueError('Guest authored caller/verifier differs from the current source: ' + name)
            if hashes['/opt/upstream/nico/source/Cargo.lock'] != expected['files']['Cargo.lock']:
                raise ValueError('NICo build changed the pinned dependency lockfile')
            result['guests'][machine] = dict(source_verification=proof, artifact_hashes=hashes)
        if result['guests'][upstream.acceptance.MACHINES[0]] != result['guests'][upstream.acceptance.MACHINES[1]]:
            raise ValueError('NICo build/source identities differ between the two fixture guests')
        for label in ('library-build', 'caller-build', 'classifier-ib', 'classifier-dpu'):
            exit_code = self.shell('infiniband-a', 'nico-' + label + '-exit', 'cat', '/opt/upstream/nico/build-records/' + label + '.exit').strip()
            if exit_code != '0':
                raise ValueError('NICo image recorded a failed stage: ' + label)
            target = self.output / ('nico-' + label + '.log')
            self.vm_command('copy-nico-' + label, 'cp', 'infiniband-a:/opt/upstream/nico/build-records/' + label + '.log', str(target))
            if label.startswith('classifier-'):
                identity = 'hardware_enumeration::tests::' + ('mlnx_ib_capable_cases' if label == 'classifier-ib' else 'is_dpu_cases')
                validate_classifier_log(target.read_text(), identity)
                result['build_classifiers'].append(dict(id=identity, status='passed', tests=1, log=target.name,
                    log_sha256=hashlib.sha256(target.read_bytes()).hexdigest(), scope='pristine upstream unit test executed during the image build'))
        for name in ('source-before.log', 'source-after.log', 'rustc.txt', 'cargo.txt', 'packages.tsv'):
            self.vm_command('copy-nico-' + name.replace('.', '-'), 'cp',
                            'infiniband-a:/opt/upstream/nico/build-records/' + name, str(self.output / ('nico-' + name)))
        self.save()

    def nico(self, _device):
        suite = self.report['suites']['nico'] = dict(status='running', scope=SCOPE, cases=[])
        for machine in upstream.acceptance.MACHINES:
            info = self.report['active_ports'][machine]
            device = info['device']
            guid = info['node_guid'].replace(':', '').lower()
            pci_path = self.shell(machine, machine + '-nico-pci-path', 'readlink', '-f', f'/sys/class/infiniband/{device}/device').strip()
            pci = Path(pci_path).name
            udev = self.shell(machine, machine + '-nico-udev-properties', 'udevadm', 'info', '--query=property', '--path=/sys/class/infiniband/' + device)
            pci_udev = self.shell(machine, machine + '-nico-pci-properties', 'udevadm', 'info', '--query=property', '--path=' + pci_path)
            label = machine + '-nico-discovery'
            unit = 'ib-nico-discovery-' + machine[-1] + '.service'
            args = [self.vm, 'shell', machine, '--', 'sudo', 'systemd-run', '--quiet', '--wait', '--pipe', '--collect',
                    '--unit=' + unit, '--property=RuntimeMaxSec=50s', 'timeout', '--kill-after=5s', '45s',
                    'python3', '/opt/upstream/nico/check-discovery.py', '--device', device, '--expect-pci', pci, '--expect-guid', guid]
            try:
                record, text = self.attempt(label, args, 65)
                record.update(machine=machine, expected_pci=pci, expected_node_guid=guid,
                              udev_properties=dict(line.split('=', 1) for line in udev.splitlines() if '=' in line),
                              pci_properties=dict(line.split('=', 1) for line in pci_udev.splitlines() if '=' in line))
                try:
                    parsed = json.loads(text)
                    checker.validate_report(parsed, pci, guid)
                    if parsed.get('status') != 'passed' or parsed.get('expected_pci') != pci or parsed.get('expected_node_guid') != guid or parsed.get('rdma_device') != device:
                        raise ValueError('NICo caller did not attest the expected fixture identity')
                    record['discovery'] = parsed
                except (ValueError, KeyError, TypeError) as error:
                    record.update(status='failed', verification_error=str(error))
                suite['cases'].append(record)
                self.report['cases'].append(record)
                self.save()
            finally:
                upstream.perftest.stop_unit(self, machine, unit, label)
        suite.update(upstream.summarize(suite['cases']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', default='infiniband/nico-discovery-amd64:latest')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--input-cache', type=Path, help='Reuse verified NICo build inputs without copying them into the fixture')
    parser.add_argument('--plan', action='store_true')
    args = parser.parse_args()
    if args.plan:
        print(json.dumps(dict(profile=PROFILE, source_pins=json.loads((HERE / 'sources.json').read_text()), image=args.image), indent=2))
        return 0
    if platform.machine() != 'x86_64':
        parser.error('The pinned NICo toolchain/image requires native Linux AMD64')
    vm = upstream.acceptance.require_host()
    output = (args.output or upstream.FIXTURE / 'output' / ('nico-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))).resolve()
    output.mkdir(parents=True, exist_ok=False)
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, upstream.perftest.interrupt)
    run = NicoDiscovery(output, vm, args.image, args.input_cache.resolve() if args.input_cache else None)
    passed = run.execute()
    print('NICo authored-discovery report:', output / 'report.json', flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
