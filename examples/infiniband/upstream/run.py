#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Run an explicit upstream compatibility profile on disposable native IB guests."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import signal
import sys

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent
sys.path.insert(0, str(FIXTURE))
import acceptance
import perftest
from results import gtest_result, summarize, unittest_result
from prepare import runtime_sources, verify
import lifecycle

GOOGLE_BINARIES = ('device_test', 'pd_test', 'cq_test', 'mr_test', 'qp_test', 'rc_test', 'ud_test')
SUITES = ('perftest', 'pyverbs', 'google')


def toolchain_directory(machine=None):
    machine = platform.machine() if machine is None else machine
    if machine == 'x86_64':
        return HERE
    if machine in ('aarch64', 'arm64'):
        return HERE / 'arm64'
    raise ValueError('The upstream fixture requires native AMD64 or ARM64')


def validate_guests(inventory, architecture):
    expected = 'aarch64' if architecture == 'arm64' else 'x86_64'
    actual = [m for m in inventory['machines'] if m['name'] in acceptance.MACHINES]
    if (len(actual) != 2 or {m['name'] for m in actual} != set(acceptance.MACHINES)
            or any(m['arch'] != expected or m['cpu_model'] != 'host'
                   or m['runtime']['accelerator'] != 'kvm' for m in actual)):
        raise RuntimeError(f'The upstream fixture requires two native {architecture} KVM guests with host CPU')


def pyverbs_inventory(text, exit_code):
    found = re.findall(r'^tests\.[\w.]+$', text, re.MULTILINE)
    expected = json.loads((HERE / 'sources.json').read_text())['pyverbs_default_inventory']
    digest = hashlib.sha256(json.dumps(sorted(found), separators=(',', ':')).encode()).hexdigest()
    if (exit_code not in (0, 5) or not re.search(r'^Ran 0 tests in ', text, re.MULTILINE)
            or not re.search(r'^NO TESTS RAN$', text, re.MULTILINE)
            or len(found) != expected['count'] or len(found) != len(set(found)) or digest != expected['sha256']):
        raise ValueError('Pyverbs discovery did not return the complete pinned default inventory')
    return found


def load_profile(name):
    profile = json.loads((HERE / 'profiles' / (name + '.json')).read_text())
    available = profile.get('suites', SUITES)
    if not available or len(set(available)) != len(available) or set(available) - set(SUITES):
        raise ValueError('Invalid profile suite inventory')
    for suite in ('pyverbs', 'google'):
        identities = [(case.get('binary'), case['id']) for case in profile[suite]]
        if (not identities and suite in available) or len(identities) != len(set(identities)):
            raise ValueError(f'Empty or duplicate {suite} profile entries')
        for case in profile[suite]:
            if not 1 <= case['timeout_seconds'] <= 1200 or not re.fullmatch(r'[\w.]+', case['id']):
                raise ValueError('Invalid test identity or timeout')
            if suite == 'google' and case['binary'] not in GOOGLE_BINARIES:
                raise ValueError('Unrecognized Google binary')
    return profile


def selected_matrix(profile):
    if profile['name'] == 'queue-stress':
        return perftest.queue_stress_matrix(acceptance.MACHINES)
    return perftest.matrix(acceptance.MACHINES, expanded=profile['name'] == 'expanded')


def selected_suites(profile, requested=None):
    available = profile.get('suites', SUITES)
    requested = available if requested is None else requested
    if len(set(requested)) != len(requested) or set(requested) - set(available):
        raise ValueError('Select each suite once from this profile: ' + ', '.join(available))
    # Google requires a device rename and must run last.
    return [suite for suite in SUITES if suite in requested]


def google_inventory(text):
    found, suite = [], None
    for line in text.splitlines():
        stripped = line.split('#', 1)[0].rstrip()
        if re.fullmatch(r'[\w/]+\.', stripped):
            suite = stripped
        elif suite and re.fullmatch(r'  [\w/]+', stripped):
            found.append(suite + stripped.strip())
    if not found or len(found) != len(set(found)):
        raise ValueError('Empty or duplicate Google discovery inventory')
    return found


class Upstream(acceptance.Run):
    def __init__(self, output, vm, profile, suites, image, lifecycle_actions=None, reset_cycles=3):
        super().__init__(output, vm)
        self.toolchain = toolchain_directory()
        self.profile, self.suites, self.image = profile, suites, image
        self.lifecycle_actions = lifecycle_actions or []
        self.reset_cycles = reset_cycles
        self.case_sequence = 0
        self.report.update(kind='selected-upstream-compatibility', profile=profile,
                           selected_suites=suites, lifecycle_actions=self.lifecycle_actions, suites={}, cases=[], attempts=[],
                           coverage=profile['scope'], image=image)
        if self.lifecycle_actions:
            self.report.update(kind='infiniband-lifecycle-qualification',
                coverage='Selected driver and PCI lifecycle actions on both endpoints with stable identities and payload-checked recovery; no upstream suite cases executed')
        manifest = self.stack_file.read_text().replace(f'infiniband/guest-{self.architecture}:latest', image)
        self.stack_file = output / 'vm.yaml'
        manifest = manifest.replace('../../devices/mlx5/cmd/mlx5-ib', str(FIXTURE.parents[1] / 'devices/mlx5/cmd/mlx5-ib'))
        manifest = manifest.replace('memory_mib: 2048', 'memory_mib: 4096')
        self.stack_file.write_text(manifest)
        self.report['manifest_sha256'] = hashlib.sha256(manifest.encode()).hexdigest()

    def save(self):
        perftest.save(self)

    def attempt(self, label, args, timeout):
        record = dict(name=label, argv=args)
        try:
            text = self.command(label, args, timeout=timeout)
            record['status'] = 'passed'
        except acceptance.CommandFailure as error:
            text = error.output
            record.update(status='timed_out' if error.timed_out else 'failed', error=str(error))
        command = self.report['commands'][-1]
        record.update(log=command['log'], exit_code=command.get('exit_code'))
        if record['exit_code'] in (124, 137):
            record['status'] = 'timed_out'
        self.report['attempts'].append(record)
        self.save()
        return record, text

    def guest_case(self, label, command, timeout):
        self.case_sequence += 1
        unit = f'ib-upstream-case-{self.case_sequence:04d}.service'
        argv = [self.vm, 'shell', 'infiniband-a', '--', 'sudo', 'systemd-run',
                '--quiet', '--wait', '--pipe', '--collect', '--unit=' + unit,
                f'--property=RuntimeMaxSec={timeout + 10}s', 'timeout', '--signal=TERM',
                '--kill-after=5s', str(timeout), *command]
        try:
            record, text = self.attempt(label, argv, timeout + 20)
            record.update(tool_argv=command, unit=unit, guest_timeout_seconds=timeout)
            return record, text
        finally:
            # A host SSH timeout must not leave a guest test running into the next case.
            try:
                perftest.stop_unit(self, 'infiniband-a', unit, label)
            except Exception as error:
                raise RuntimeError('Cannot confirm upstream test cleanup: ' + str(error)) from error

    def identities(self):
        pins = json.loads((self.toolchain / 'sources.json').read_text())
        inputs = self.toolchain / 'build/inputs'
        for source in pins['sources']:
            verify(inputs / source['file'], source['sha256'])
        expected = runtime_sources(inputs)
        evidence = self.output / 'expected-runtime-sources.json'
        evidence.write_text(json.dumps(expected, indent=2) + '\n')
        self.report['source_pins'] = pins
        self.report['tool_identities'] = {}
        script = ('import hashlib,json;from pathlib import Path; '
                  'expected=json.loads(Path("/tmp/ib-upstream-sources.json").read_text()); '
                  'actual={p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in expected}; '
                  'assert actual==expected,"Upstream source mismatch";print(json.dumps(actual,sort_keys=True))')
        for machine in acceptance.MACHINES:
            self.vm_command(machine + '-expected-sources', 'cp', str(evidence), machine + ':/tmp/ib-upstream-sources.json')
            self.shell(machine, machine + '-verify-pristine-sources', 'python3', '-c', script)
            source_info = json.loads(self.shell(machine, machine + '-source-pins', 'cat', '/opt/upstream/upstream-sources.json'))
            for expected_source in pins['sources']:
                observed = [s for s in source_info['sources'] if s['file'] == expected_source['file']]
                if len(observed) != 1 or any(observed[0].get(k) != expected_source[k] for k in ('sha256', 'revision', 'repository', 'source_modifications')):
                    raise RuntimeError('Image source provenance differs from pinned inputs')
            identity = json.loads(self.shell(machine, machine + '-perftest-identities', 'python3', '-c', perftest.IDENTITY_SCRIPT))
            self.report['tool_identities'][machine] = identity
            packages = self.shell(machine, machine + '-package-pins', 'dpkg-query', '-W', '-f=${binary:Package}\t${Version}\n', 'python3-pyverbs', 'perftest')
            if dict(line.split('\t') for line in packages.splitlines()) != pins['packages']:
                raise RuntimeError('Guest package versions differ from the profile pins')
            self.shell(machine, machine + '-pyverbs-binary-identities', 'python3', '-c',
                       'import hashlib,json,pyverbs;from pathlib import Path; '
                       'root=Path(pyverbs.__file__).parent; '
                       'files=sorted(root.rglob("*.so"));assert files,"No Pyverbs extension binaries"; '
                       'print(json.dumps({str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files},sort_keys=True))')
            self.shell(machine, machine + '-google-binary-hashes', 'sh', '-ceu',
                       'cd /opt/upstream/google; sha256sum -c provenance/binaries.sha256; cat provenance/binaries.sha256')
        if self.report['tool_identities'][acceptance.MACHINES[0]] != self.report['tool_identities'][acceptance.MACHINES[1]]:
            raise RuntimeError('Perftest binary identities differ between guests')
        self.vm_command('copy-google-build-log', 'cp', 'infiniband-a:/opt/upstream/build-records/google-build.log', str(self.output / 'google-build.log'))
        build_exit = self.shell('infiniband-a', 'google-build-exit', 'cat', '/opt/upstream/build-records/google-build.exit').strip()
        if build_exit != '0':
            raise RuntimeError('Pinned Google build failed; see retained build log')

    def inventory_result(self, suite, found):
        expected = {case['id'] for case in self.profile[suite]}
        if len(found) != len(set(found)) or not expected.issubset(found):
            raise RuntimeError(f'{suite} inventory is missing selected tests: {sorted(expected - set(found))}')
        return [dict(id=name, selected=name in expected,
                     reason='explicit profile' if name in expected else self.profile['not_selected_reason'])
                for name in sorted(found)]

    def pyverbs(self, device):
        result = self.report['suites']['pyverbs'] = dict(status='running', cases=[])
        common = ['python3', '/opt/upstream/rdma-core/tests/run_tests.py', '--dev', device, '--port', '1', '--gid', '0']
        discovery, text = self.guest_case('pyverbs-discovery', common + ['--list-tests'], 60)
        found = pyverbs_inventory(text, discovery['exit_code'])
        discovery.update(status='discovered', interpretation='List-only mode; Python unittest may return 5 for zero executed tests')
        result['inventory'] = self.inventory_result('pyverbs', found)
        for index, selection in enumerate(self.profile['pyverbs'], 1):
            label = f'pyverbs-{index:03d}-' + selection['id'].split('.')[-1]
            record, text = self.guest_case(label, common + ['-v', selection['id']], selection['timeout_seconds'])
            record['selector'] = selection['id']
            try:
                parsed = unittest_result(text, selection['id'], record['exit_code'], selection.get('allowed_skip'))
                record['unittest'] = parsed
                if record['status'] != 'timed_out':
                    record['status'] = parsed['status']
            except (ValueError, TypeError) as error:
                record.update(status='timed_out' if record['status'] == 'timed_out' else 'failed', verification_error=str(error))
            result['cases'].append(record)
            self.save()
        result.update(summarize(result['cases']))

    def google(self, device):
        result = self.report['suites']['google'] = dict(status='running', cases=[])
        if not device.startswith('mlx5'):
            before = self.shell('infiniband-a', 'google-pci-before-rename', 'readlink', '-f', f'/sys/class/infiniband/{device}/device').strip()
            self.shell('infiniband-a', 'google-device-rename', 'sudo', 'rdma', 'dev', 'set', device, 'name', 'mlx5_0')
            after = self.shell('infiniband-a', 'google-pci-after-rename', 'readlink', '-f', '/sys/class/infiniband/mlx5_0/device').strip()
            if before != after:
                raise RuntimeError('RDMA device rename changed PCI identity')
            result['device_rename'] = dict(before=device, after='mlx5_0', pci_path=after,
                                          reason='Unchanged upstream provider detection requires the mlx5 name prefix')
            device = 'mlx5_0'
        common = ['--device_name=' + device, '--port_num=1', '--gid_index=0', '--verbs_mtu=1024', '--gtest_color=no']
        found = []
        for binary in GOOGLE_BINARIES:
            record, text = self.guest_case('google-discovery-' + binary, ['/opt/upstream/google/bin/' + binary, *common, '--gtest_list_tests'], 30)
            if record['status'] != 'passed':
                raise RuntimeError('Google test discovery failed: ' + binary)
            inventory = google_inventory(text)
            found.extend(inventory)
            wanted = {case['id'] for case in self.profile['google'] if case['binary'] == binary}
            if not wanted.issubset(inventory):
                raise RuntimeError('Google binary is missing selected test names: ' + binary)
        result['inventory'] = self.inventory_result('google', found)
        for index, selection in enumerate(self.profile['google'], 1):
            label = f'google-{index:03d}-' + selection['id'].replace('.', '-')
            guest_xml = '/tmp/' + label + '.xml'
            record, _ = self.guest_case(label, ['/opt/upstream/google/bin/' + selection['binary'], *common,
                '--gtest_filter=' + selection['id'], '--gtest_output=xml:' + guest_xml], selection['timeout_seconds'])
            record.update(selector=selection['id'], binary=selection['binary'])
            xml_file = self.output / (label + '.xml')
            copied, _ = self.attempt(label + '-xml', [self.vm, 'cp', 'infiniband-a:' + guest_xml, str(xml_file)], 30)
            try:
                if copied['status'] != 'passed':
                    raise ValueError('Missing gtest XML evidence')
                parsed = gtest_result(xml_file.read_text(), selection['id'], record['exit_code'])
                record.update(gtest=parsed, xml=xml_file.name, xml_sha256=hashlib.sha256(xml_file.read_bytes()).hexdigest())
                if record['status'] != 'timed_out':
                    record['status'] = parsed['status']
            except (ValueError, TypeError) as error:
                record.update(status='timed_out' if record['status'] == 'timed_out' else 'failed', verification_error=str(error))
            result['cases'].append(record)
            self.save()
        result.update(summarize(result['cases']))

    def execute(self):
        owned, baseline, stacks_before = False, None, None
        try:
            self.vm_command('version', 'version', '--format', 'json')
            self.vm_command('doctor', 'doctor', timeout=120)
            baseline = self.inventory('inventory-before')
            self.report['inventory_before'] = baseline
            if {m['name'] for m in baseline['machines']}.intersection(acceptance.MACHINES):
                raise RuntimeError('Fixture VM names already exist; refusing ownership')
            stacks_before = self.vm_command('stacks-before', 'stack', 'list')
            if any(line.split()[:1] == [acceptance.STACK] for line in stacks_before.splitlines()):
                raise RuntimeError('Fixture stack already exists; refusing ownership')
            self.vm_command('validate', 'stack', 'validate', '-f', str(self.stack_file))
            self.vm_command('image-layers', 'image', 'layers', self.image)
            self.record_sources()
            owned = True  # A partially successful startup also belongs to this run.
            self.vm_command('up', 'stack', 'up', '-f', str(self.stack_file), timeout=900)
            running = self.inventory('inventory-running')
            validate_guests(running, self.architecture)
            devices = {}
            for machine in acceptance.MACHINES:
                self.vm_command(machine + '-copy', 'cp', str(FIXTURE / 'guest.py'), machine + ':/tmp/infiniband-guest.py')
                devices[machine] = json.loads(self.shell(machine, machine + '-setup', 'sudo', 'python3', '/tmp/infiniband-guest.py', 'setup', machine[-1]))
            self.identities()
            self.shell('infiniband-a', 'start-opensm', 'sudo', 'systemd-run', '--unit=vmctl-infiniband-sm',
                       '--property=RuntimeMaxSec=14400', '/usr/sbin/opensm', '--guid', devices['infiniband-a']['port_guid'],
                       '--log_file', '/tmp/infiniband-opensm.log', '--console', 'off')
            active = self.wait_subnet('initial')
            self.report['active_ports'] = active
            for suite in self.suites:
                try:
                    if suite == 'perftest':
                        cases = selected_matrix(self.profile)
                        self.report['planned_cases'] = cases
                        for case in cases:
                            perftest.pair(self, case, active)
                        self.report['suites'][suite] = dict(summarize(self.report['cases']), cases=self.report['cases'],
                            scope='Operation/completion checks; ordinary perftest does not validate payload integrity or physical performance')
                    else:
                        getattr(self, suite)(active['infiniband-a']['device'])
                except Exception as error:
                    self.report['suites'].setdefault(suite, {}).update(status='failed', error=str(error))
                    # Test-unit cleanup failures make subsequent workloads unsafe to interpret.
                    if 'cleanup' in str(error).lower():
                        raise
                self.save()
            if self.lifecycle_actions:
                lifecycle.qualify(self, self.lifecycle_actions, active, self.reset_cycles)
            statuses = [self.report['suites'][suite]['status'] for suite in self.suites]
            if self.lifecycle_actions:
                statuses.append(self.report['lifecycle']['status'])
            self.report['status'] = ('passed_with_skips' if 'passed_with_skips' in statuses else 'passed') if all(s in ('passed', 'passed_with_skips') for s in statuses) else 'failed'
        except BaseException as error:
            self.report.update(status='interrupted' if isinstance(error, KeyboardInterrupt) else 'failed', error=str(error))
            if self.report.get('lifecycle', {}).get('status') == 'running':
                self.report['lifecycle'].update(status='failed', error=str(error))
        finally:
            for number in (signal.SIGINT, signal.SIGTERM):
                signal.signal(number, signal.SIG_IGN)
            cleanup_errors = []
            if owned:
                try:
                    self.native_logs()
                except Exception as error:
                    self.report.setdefault('collection_errors', []).append(str(error))
                for machine in acceptance.MACHINES:
                    for label, command in (('kernel', ['sudo', 'dmesg']), ('serial', None)):
                        try:
                            if command:
                                self.shell(machine, machine + '-' + label, *command, timeout=20)
                            else:
                                self.vm_command(machine + '-serial', 'logs', machine, timeout=20)
                        except Exception as error:
                            self.report.setdefault('collection_errors', []).append(str(error))
                try:
                    self.shell('infiniband-a', 'opensm-log', 'sudo', 'cat', '/tmp/infiniband-opensm.log', timeout=20)
                except Exception as error:
                    self.report.setdefault('collection_errors', []).append(str(error))
                try:
                    self.vm_command('down', 'stack', 'down', '-f', str(self.stack_file), timeout=180)
                except Exception as error:
                    cleanup_errors.append(str(error))
            try:
                after = self.inventory('inventory-after')
                self.report['inventory_after'] = after
                stacks_after = self.vm_command('stacks-after', 'stack', 'list')
                if baseline is not None and after != baseline:
                    cleanup_errors.append('VM inventory differs from the pre-run inventory')
                if stacks_before is not None and stacks_after != stacks_before:
                    cleanup_errors.append('Stack inventory differs from the pre-run inventory')
            except Exception as error:
                cleanup_errors.append(str(error))
            self.report['cleanup'] = 'failed' if cleanup_errors else ('passed' if owned else 'not_needed')
            if cleanup_errors:
                self.report['cleanup_errors'] = cleanup_errors
            if cleanup_errors or self.report.get('collection_errors'):
                self.report['status'] = 'failed'
            self.report['finished'] = datetime.now(timezone.utc).isoformat()
            self.save()
        return self.report['status'] in ('passed', 'passed_with_skips') and self.report['cleanup'] == 'passed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=('baseline', 'expanded', 'queue-stress'), default='baseline')
    parser.add_argument('--suites', nargs='+', choices=SUITES)
    parser.add_argument('--image', help='Prepared image (default: upstream image for the native architecture)')
    parser.add_argument('--output', type=Path, help='Fresh output directory (default: timestamped fixture output)')
    parser.add_argument('--plan', action='store_true', help='Print the exact selected inventory without running VMs')
    parser.add_argument('--vm', type=Path, help='Explicit vm client; must match the running user daemon (for disposable core-development guests)')
    parser.add_argument('--lifecycle', nargs='+', choices=('unbind-rebind', 'function-reset'),
                        help='Run only the specified lifecycle qualification actions, on both endpoints')
    parser.add_argument('--reset-cycles', type=int, default=3,
                        help='Function-reset cycles per endpoint, 1 through 100 (default: 3)')
    args = parser.parse_args()
    profile = load_profile(args.profile)
    try:
        suites = selected_suites(profile, args.suites)
    except ValueError as error:
        parser.error(str(error))
    if args.lifecycle:
        if len(set(args.lifecycle)) != len(args.lifecycle):
            parser.error('Each lifecycle action may be selected only once')
        suites = []
    try:
        lifecycle_cases = lifecycle.case_plan(args.lifecycle or [], args.reset_cycles)
    except ValueError as error:
        parser.error(str(error))
    if args.plan:
        print(json.dumps(dict(profile=profile, suites=suites, lifecycle=args.lifecycle, lifecycle_cases=lifecycle_cases,
                              perftest=selected_matrix(profile)), indent=2))
        return 0
    try:
        toolchain = toolchain_directory()
    except ValueError as error:
        parser.error(str(error))
    image = args.image or ('infiniband/upstream-arm64:latest' if toolchain.name == 'arm64' else 'infiniband/upstream-amd64:latest')
    vm = acceptance.require_host(args.vm) if args.vm is not None else acceptance.require_host()
    output = (args.output or FIXTURE / 'output' / ('upstream-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))).resolve()
    output.mkdir(parents=True, exist_ok=False)
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, perftest.interrupt)
    run = Upstream(output, vm, profile, suites, image, args.lifecycle, args.reset_cycles)
    result = run.execute()
    print('Upstream compatibility report:', output / 'report.json', flush=True)
    return 0 if result else 1


if __name__ == '__main__':
    sys.exit(main())
