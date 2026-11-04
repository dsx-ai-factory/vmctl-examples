#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Result, provenance and ownership regressions; no KVM or network required."""
import hashlib
import io
import json
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

UPSTREAM = Path(__file__).resolve().parents[1] / 'upstream'
sys.path.insert(0, str(UPSTREAM))
import perftest
import prepare
import run
import lifecycle
import lifecycle_guest
from results import gtest_result, summarize, unittest_result

SELECTOR = 'tests.test_device.DeviceTest.test_open_dev'


def unittest_output(ending='OK', outcome='ok', identity=SELECTOR):
    return f'test_open_dev ({identity})\nOpen a device. ... {outcome}\n\nRan 1 test in 0.01s\n\n{ending}\n'


def xml_output(extra='', name='Open', result='completed'):
    return (f'<testsuites tests="1" failures="0" errors="0" disabled="0">'
            f'<testsuite><testcase classname="DeviceTest" name="{name}" status="run" result="{result}">'
            f'{extra}</testcase></testsuite></testsuites>')


class ResultTests(unittest.TestCase):
    def test_unittest_zero_exit_requires_one_exact_completed_case(self):
        self.assertEqual(unittest_result(unittest_output(), SELECTOR, 0)['status'], 'passed')
        for text in [unittest_output().replace('Ran 1 test', 'Ran 0 tests'),
                     unittest_output(identity='tests.other.Class.test_open_dev'),
                     unittest_output() + unittest_output(), 'OK\n']:
            with self.subTest(text=text), self.assertRaises(ValueError):
                unittest_result(text, SELECTOR, 0)

    def test_nonzero_exit_never_becomes_pass(self):
        self.assertEqual(unittest_result(unittest_output(), SELECTOR, 1)['status'], 'failed')
        self.assertEqual(gtest_result(xml_output(), 'DeviceTest.Open', 1)['status'], 'failed')

    def test_skip_requires_exact_declared_reason_and_stays_visible(self):
        text = unittest_output('OK (skipped=1)', "skipped 'Requires Ethernet'")
        self.assertEqual(unittest_result(text, SELECTOR, 0)['status'], 'skipped')
        self.assertEqual(unittest_result(text, SELECTOR, 0, {'reason': 'Another reason'})['status'], 'skipped')
        result = unittest_result(text, SELECTOR, 0, {'reason': 'Requires Ethernet'})
        self.assertEqual(result['status'], 'allowed_skip')
        self.assertEqual(result['passed'], 0)
        self.assertEqual(summarize([result])['status'], 'failed')
        self.assertEqual(summarize([result, {'status': 'passed'}])['status'], 'passed_with_skips')

    def test_xml_requires_exact_inventory_and_completion(self):
        self.assertEqual(gtest_result(xml_output(), 'DeviceTest.Open', 0)['status'], 'passed')
        for text in [xml_output(name='Other'), xml_output(result='suppressed'), '<broken',
                     xml_output().replace('tests="1"', 'tests="0"')]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                gtest_result(text, 'DeviceTest.Open', 0)
        skipped = gtest_result(xml_output('<skipped message="Unsupported"/>', result='skipped'), 'DeviceTest.Open', 0)
        self.assertEqual(skipped['status'], 'skipped')
        self.assertEqual(summarize([{'status': 'passed'}, skipped])['status'], 'failed')

    def test_perftest_rejects_wrong_size_count_duplicate_and_nonfinite(self):
        case = perftest.matrix(('infiniband-a', 'infiniband-b'))[0]
        header = 'Link type : IB\nConnection type : RC\n'
        row = '64 1000 0.0 1.2 0.01\n'
        self.assertEqual(perftest.check_result(header + row, case)['bytes'], 64)
        for bad in ['65 1000 0 1 1\n', '64 999 0 1 1\n', '64 1000 nan 1 1\n', row + row]:
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                perftest.check_result(header + bad, case)

    def test_google_discovery_preserves_parameterized_names(self):
        self.assertEqual(run.google_inventory('Case.\n  Basic\nGroup/Case.\n  Param/0  # GetParam() = 1\n'),
                         ['Case.Basic', 'Group/Case.Param/0'])
        with self.assertRaises(ValueError):
            run.google_inventory('Case.\n  Basic\n  Basic\n')

    def test_profiles_and_matrix_keep_explicit_original_coverage(self):
        baseline = run.load_profile('baseline')
        expanded = run.load_profile('expanded')
        self.assertEqual((len(baseline['pyverbs']), len(baseline['google'])), (66, 40))
        self.assertEqual((len(expanded['pyverbs']), len(expanded['google'])), (78, 63))
        for suite in ['pyverbs', 'google']:
            self.assertTrue({c['id'] for c in baseline[suite]}.issubset({c['id'] for c in expanded[suite]}))
        matrix = perftest.matrix(('infiniband-a', 'infiniband-b'))
        self.assertEqual(len(matrix), 28)
        self.assertEqual(len({c['port'] for c in matrix}), 28)
        for case in matrix:
            if 'read' in case['tool']:
                self.assertNotIn('-I', perftest.arguments(case, 'mlx5_0'))
        expanded_matrix = perftest.matrix(('infiniband-a', 'infiniband-b'), expanded=True)
        self.assertEqual(len(expanded_matrix), 52)
        self.assertEqual(expanded_matrix[:28], matrix)
        self.assertEqual(sum(c['connection'] == 'UC' for c in expanded_matrix), 16)
        self.assertEqual(sum('atomic_operation' in c for c in expanded_matrix), 8)
        for case in expanded_matrix[44:]:
            args = perftest.arguments(case, 'mlx5_0')
            self.assertNotIn('-I', args)
            self.assertEqual(args[args.index('-s') + 1], '8')
            self.assertEqual(args[args.index('-A') + 1], case['atomic_operation'])

    def test_discovery_exit_five_requires_exact_complete_inventory(self):
        names = ['tests.a.Case.test_a', 'tests.a.Case.test_b']
        pins = {'pyverbs_default_inventory': {'count': 2, 'sha256': hashlib.sha256(
            json.dumps(names, separators=(',', ':')).encode()).hexdigest()}}
        text = 'Ran 0 tests in 0.00s\nNO TESTS RAN\n' + '\n'.join(names) + '\n'
        with patch.object(Path, 'read_text', return_value=json.dumps(pins)):
            self.assertEqual(run.pyverbs_inventory(text, 5), names)
            for bad, code in [(text.replace(names[1] + '\n', ''), 5), (text, 1),
                              (text.replace('NO TESTS RAN', 'ERROR'), 5)]:
                with self.subTest(code=code), self.assertRaises(ValueError):
                    run.pyverbs_inventory(bad, code)
        self.assertEqual(unittest_result(unittest_output(), SELECTOR, 5)['status'], 'failed')

    def test_random_ud_resource_skip_is_exact_and_never_weakens_traffic(self):
        profile = run.load_profile('baseline')
        policies = {case['id']: case['allowed_skip'] for case in profile['pyverbs'] if 'allowed_skip' in case}
        expected = {'test_create_ud_qp_ex_no_attr': 'without', 'test_create_ud_qp_ex_with_attr': 'with',
                    'test_query_ud_qp': 'without', 'test_modify_ud_qp': 'without',
                    'test_create_ud_qp_with_privileged_qkey': 'without'}
        for name, qualifier in expected.items():
            identity = 'tests.test_qp.QPTest.' + name
            reason = f'Create UD QP {qualifier} extended attrs is not supported'
            self.assertEqual(policies[identity]['reason'], reason)
            text = unittest_output('OK (skipped=1)', "skipped '" + reason + "'", identity)
            parsed = unittest_result(text, identity, 0, policies[identity])
            self.assertEqual((parsed['status'], parsed['passed']), ('allowed_skip', 0))
            self.assertEqual(unittest_result(text.replace(reason, 'Different unsupported operation'), identity, 0,
                                             policies[identity])['status'], 'skipped')
            self.assertEqual(unittest_result(text, identity, 1, policies[identity])['status'], 'failed')
        self.assertEqual(len(policies), 11)
        for case in profile['pyverbs']:
            if case['id'].startswith('tests.test_qpex.') or case['id'].startswith('tests.test_cqex.CqExTestCase.'):
                self.assertNotIn('allowed_skip', case)

    def test_long_upstream_stress_retains_its_exact_selection_and_bound(self):
        cases = run.load_profile('expanded')['google']
        stress = [case for case in cases if case['id'] == 'LoopbackRcQpTest.SendManyWithOneOutstanding']
        self.assertEqual(len(stress), 1)
        self.assertEqual(stress[0]['timeout_seconds'], 1200)
        self.assertEqual(cases[-1], stress[0])
        self.assertNotIn('allowed_skip', stress[0])
        self.assertTrue(all(case['timeout_seconds'] == 90 for case in cases if case not in stress))
        with tempfile.TemporaryDirectory() as directory:
            runner = FakeRun(Path(directory)); runner.case_sequence = 0
            runner.attempt = Mock(return_value=({'status': 'passed'}, ''))
            with patch.object(perftest, 'stop_unit'):
                record, _ = runner.guest_case('long-stress', ['unchanged-test', '--gtest_filter=' + stress[0]['id']], 1200)
            argv, host_timeout = runner.attempt.call_args.args[1:]
            self.assertIn('--property=RuntimeMaxSec=1210s', argv)
            self.assertIn('1200', argv)
            self.assertEqual(host_timeout, 1220)
            self.assertEqual(record['guest_timeout_seconds'], 1200)

    def test_queue_stress_requires_real_depth_credit_and_wrap_workload(self):
        profile = run.load_profile('queue-stress')
        self.assertEqual(run.selected_suites(profile), ['perftest'])
        with self.assertRaises(ValueError):
            run.selected_suites(profile, ['pyverbs'])
        matrix = run.selected_matrix(profile)
        self.assertEqual(len(matrix), 14)
        self.assertEqual(len({c['port'] for c in matrix}), 14)
        self.assertEqual(sum(c['server'] == 'infiniband-a' for c in matrix), 7)
        self.assertEqual(sum(c['server'] == 'infiniband-b' for c in matrix), 7)
        for case in matrix:
            args = perftest.arguments(case, 'mlx5_0')
            self.assertEqual(args[args.index('-n') + 1], '4096')
            self.assertEqual(args[args.index('-t') + 1], '1024')
            self.assertEqual(args[args.index('-Q') + 1], '1')
            client = 'TX depth : 1024\nCQ Moderation : 1\n'
            server = 'CQ Moderation : 1\n'
            if 'rx_depth' in case:
                self.assertEqual(args[args.index('-r') + 1], '1024')
                server += 'RX depth : 1024\n'
            if 'outstanding' in case:
                self.assertEqual(args[args.index('-o') + 1], '16')
                client += 'Outstand reads : 16\n'
                server += 'Outstand reads : 16\n'
                with self.assertRaises(RuntimeError):
                    perftest.check_configuration(client.replace('reads : 16', 'reads : 8'), case, 'client')
            perftest.check_configuration(client, case, 'client')
            perftest.check_configuration(server, case, 'server')
            for bad in (client.replace('1024', '512'), client + 'TX depth : 1024\n', ''):
                with self.assertRaises(RuntimeError):
                    perftest.check_configuration(bad, case, 'client')
            header = 'Link type : IB\nConnection type : ' + case['connection'] + '\n'
            perftest.check_result(header + f'{case["size"]} 4096 0 1 1\n', case)
            with self.assertRaises(RuntimeError):
                perftest.check_result(header + f'{case["size"]} 1000 0 1 1\n', case)
        self.assertEqual(len(run.selected_matrix(run.load_profile('baseline'))), 28)
        self.assertEqual(len(run.selected_matrix(run.load_profile('expanded'))), 52)


class PreparationTests(unittest.TestCase):
    def test_source_composition_includes_recipes_but_excludes_generated_inputs(self):
        repository = UPSTREAM.parents[2]
        contexts = [UPSTREAM / 'build', UPSTREAM / 'arm64/build', UPSTREAM / 'nico/build']
        sources = set()
        for context in contexts:
            for filename in ['Image.pkr.hcl', 'provision.sh']:
                source = context / filename
                self.assertTrue(source.is_file(), source)
                sources.add(source)
        # Source-composed qualification trees need not contain .git. Reproduce
        # the real ignore hierarchy in an isolated repository instead.
        ignores = {parent / '.gitignore' for context in contexts for parent in [context, *context.parents]
                   if parent.is_relative_to(repository) and (parent / '.gitignore').is_file()}
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory)
            for source in sources | ignores:
                target = snapshot / source.relative_to(repository)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())
            subprocess.run(['git', 'init', '-q', str(snapshot)], check=True)
            discoverable = set(subprocess.check_output(
                ['git', 'ls-files', '--cached', '--others', '--exclude-standard'],
                cwd=snapshot, text=True).splitlines())
            for source in sources:
                self.assertIn(str(source.relative_to(repository)), discoverable)
            for context in contexts:
                generated = context / 'inputs/source-archive.tar.gz'
                ignored = subprocess.run(
                    ['git', 'check-ignore', '--no-index', '-q', str(generated.relative_to(repository))],
                    cwd=snapshot, check=False)
                self.assertEqual(ignored.returncode, 0, generated)

    def test_corrupt_cached_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.tar.gz'
            path.write_bytes(b'corrupted')
            with self.assertRaises(ValueError):
                prepare.verify(path, hashlib.sha256(b'expected').hexdigest())

    def test_runtime_source_hashes_come_from_archive_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for filename, members in [('rdma-core.tar.gz', [('root/tests/check.py', b'assert True\n'), ('root/elsewhere.py', b'ignored')]),
                                      ('google-rdma-unit-test.tar.gz', [('root/unit/rc_test.cc', b'original')])]:
                with tarfile.open(root / filename, 'w:gz') as archive:
                    for name, data in members:
                        info = tarfile.TarInfo(name); info.size = len(data)
                        archive.addfile(info, io.BytesIO(data))
            result = prepare.runtime_sources(root)
            self.assertEqual(result, {
                '/opt/upstream/rdma-core/tests/check.py': hashlib.sha256(b'assert True\n').hexdigest(),
                '/opt/upstream/google-rdma-unit-test/unit/rc_test.cc': hashlib.sha256(b'original').hexdigest()})


class FakeRun(run.Upstream):
    def __init__(self, output, startup_error=None, preexisting=False):
        self.output, self.vm = output, 'vm'
        self.stack_file = output / 'vm.yaml'
        self.profile, self.suites, self.image = run.load_profile('baseline'), [], 'test-image'
        self.report = dict(commands=[], cases=[], suites={})
        self.startup_error, self.preexisting, self.removed = startup_error, preexisting, False
        self.called = []

    def vm_command(self, label, *args, **kwargs):
        self.called.append(label)
        if label == 'up' and self.startup_error:
            raise self.startup_error
        if label == 'down': self.removed = True
        return 'NAME MANIFEST STATUS VMS NETWORKS VOLUMES\n' if label.startswith('stacks-') else ''

    def inventory(self, label):
        self.called.append(label)
        return {'machines': [{'name': 'infiniband-a'}]} if self.preexisting else {'machines': []}

    def shell(self, *args, **kwargs): return ''
    def record_sources(self): pass
    def native_logs(self): pass


class OwnershipTests(unittest.TestCase):
    def test_native_architecture_selects_manifest_pins_and_rejects_emulation(self):
        for machine, architecture, guest_arch in [('x86_64', 'amd64', 'x86_64'),
                                                   ('aarch64', 'arm64', 'aarch64')]:
            with self.subTest(machine=machine), tempfile.TemporaryDirectory() as directory, \
                    patch.object(run.platform, 'machine', return_value=machine):
                image = f'infiniband/upstream-{architecture}:test'
                runner = run.Upstream(Path(directory), 'vm', run.load_profile('baseline'), ['perftest'], image)
                manifest = runner.stack_file.read_text()
                self.assertEqual(runner.architecture, architecture)
                self.assertEqual(runner.toolchain, UPSTREAM / 'arm64' if architecture == 'arm64' else UPSTREAM)
                self.assertEqual(manifest.count('image: ' + image), 2)
                self.assertEqual(manifest.count('arch: ' + guest_arch), 2)
                self.assertNotIn(f'infiniband/guest-{architecture}:latest', manifest)
                inventory = dict(machines=[dict(name=name, arch=guest_arch, cpu_model='host',
                                               runtime=dict(accelerator='kvm')) for name in run.acceptance.MACHINES])
                run.validate_guests(inventory, architecture)
                inventory['machines'][0]['runtime']['accelerator'] = 'tcg'
                with self.assertRaises(RuntimeError):
                    run.validate_guests(inventory, architecture)
                inventory['machines'][0]['runtime']['accelerator'] = 'kvm'
                inventory['machines'][0]['arch'] = 'x86_64' if architecture == 'arm64' else 'aarch64'
                with self.assertRaises(RuntimeError):
                    run.validate_guests(inventory, architecture)
        with self.assertRaises(ValueError):
            run.toolchain_directory('riscv64')

    def test_partial_startup_and_interruption_always_remove_owned_stack(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(signal, 'signal'):
            for error in [RuntimeError('Partial startup'), perftest.Interrupted('Signal')]:
                runner = FakeRun(Path(directory), startup_error=error)
                self.assertFalse(runner.execute())
                self.assertTrue(runner.removed)
                self.assertEqual(runner.report['cleanup'], 'passed')
                self.assertIn('inventory-after', runner.called)

    def test_preexisting_fixture_is_never_owned_or_removed(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(signal, 'signal'):
            runner = FakeRun(Path(directory), preexisting=True)
            self.assertFalse(runner.execute())
            self.assertFalse(runner.removed)
            self.assertNotIn('up', runner.called)
            self.assertEqual(runner.report['cleanup'], 'not_needed')

    def test_guest_cleanup_failure_aborts_following_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = FakeRun(Path(directory)); runner.case_sequence = 0
            runner.attempt = lambda *args: ({'status': 'passed'}, '')
            with patch.object(perftest, 'stop_unit', side_effect=RuntimeError('stop failed')):
                with self.assertRaisesRegex(RuntimeError, 'Cannot confirm upstream test cleanup'):
                    runner.guest_case('case', ['test'], 10)

    def test_cleanup_retry_requires_final_state_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = FakeRun(Path(directory))
            calls = []
            def shell(machine, label, *args, **kwargs):
                calls.append((label, kwargs['timeout']))
                if len(calls) == 1:
                    raise run.acceptance.CommandFailure('SSH stalled', '', timed_out=True)
                return 'UNIT_CLEANED unit=owned.service state=inactive pid=0\n'
            runner.shell = shell
            perftest.stop_unit(runner, 'infiniband-a', 'owned.service', 'probe')
            self.assertEqual(calls, [('probe-stop', 40), ('probe-stop-retry', 40)])
            runner.shell = lambda *args, **kwargs: ''
            with self.assertRaisesRegex(RuntimeError, 'cleanup confirmation'):
                perftest.stop_unit(runner, 'infiniband-a', 'owned.service', 'probe')


def ports():
    return {machine: dict(device='ibp9s0', node_guid='node-' + machine, port_guid='port-' + machine,
                          gid='gid-' + machine, state='4: ACTIVE', physical_state='5: LinkUp', lid=index)
            for index, machine in enumerate(run.acceptance.MACHINES, 1)}


def guest_environment():
    return dict(boot_id='same-boot', other_pci={'0000:00:01.0': dict(driver='virtio-pci')},
                other_network={'eth0': dict(address='02:49:42:00:00:01', operstate='up')})


class LifecycleTests(unittest.TestCase):
    def test_missing_function_reset_is_unqualified_on_both_endpoints(self):
        runner = Mock()
        runner.report = {}
        capability = dict(pci='0000:09:00.0', driver='mlx5_core', reset_exists=False,
                          reset_methods=[], function_reset=None, infiniband_devices=['ibp9s0'])
        runner.shell.return_value = json.dumps(dict(action='discover', after=capability,
            environment_before=guest_environment(), environment_after=guest_environment()))
        with patch.object(run.acceptance, 'check_probe_image', return_value={}), \
                patch.object(lifecycle, 'checked_transfers'):
            lifecycle.qualify(runner, ['function-reset'], ports())
        result = runner.report['lifecycle']
        self.assertEqual(result['status'], 'unqualified')
        self.assertEqual([case['status'] for case in result['cases']], ['unqualified'] * 6)
        self.assertFalse(any('stop-sm' in call.args[1] for call in runner.shell.call_args_list))

    def test_stable_guids_require_real_link_recovery_and_distinct_lids(self):
        before = ports(); after = ports()
        lifecycle.stable_identities(before, after)
        for key, value in [('node_guid', 'changed'), ('port_guid', 'changed'), ('gid', 'changed'),
                           ('state', '2: INIT'), ('physical_state', '3: Disabled'), ('lid', 1)]:
            after = ports(); after['infiniband-b'][key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                lifecycle.stable_identities(before, after)

    def test_unbind_reset_bind_validate_transitions_not_file_existence(self):
        pci = '0000:09:00.0'
        bound = dict(pci=pci, driver='mlx5_core', infiniband_devices=['ibp9s0'], function_reset='flr',
                     reset_capabilities={'flr': True}, reset_methods=['flr', 'bus'])
        unbound = dict(bound, driver=None, infiniband_devices=[])
        reset = dict(requested_method='flr', selected_methods=['flr'], reset_write_completed=True,
                     restored_methods=['flr', 'bus'])
        for action, before, after in [('unbind', bound, unbound), ('function-reset', unbound, unbound), ('bind', unbound, bound)]:
            record = dict(action=action, completed=True, before=before, after=after, reset=reset,
                          environment_before=guest_environment(), environment_after=guest_environment())
            lifecycle.validate_action(record, action, pci)
            wrong = json.loads(json.dumps(record)); wrong['after']['pci'] = '0000:00:01.0'
            with self.assertRaises(RuntimeError): lifecycle.validate_action(wrong, action, pci)
        with self.assertRaises(RuntimeError):
            lifecycle.validate_action(dict(action='unbind', completed=True, before=bound, after=bound), 'unbind', pci)
        with self.assertRaises(RuntimeError):
            lifecycle.validate_action(dict(action='function-reset', completed=True, before=bound, after=bound), 'function-reset', pci)

    def test_reset_report_requires_exclusive_method_and_pci_capability(self):
        pci = '0000:09:00.0'
        state = dict(pci=pci, driver=None, infiniband_devices=[], function_reset='flr',
                     reset_capabilities={'flr': True}, reset_methods=['flr', 'bus'])
        record = dict(action='function-reset', completed=True, before=state, after=state,
                      reset=dict(requested_method='flr', selected_methods=['flr'], reset_write_completed=True,
                                 restored_methods=['flr', 'bus']),
                      environment_before=guest_environment(), environment_after=guest_environment())
        lifecycle.validate_action(record, 'function-reset', pci)
        for key, value in [('selected_methods', ['flr', 'bus']), ('requested_method', 'bus'),
                           ('reset_write_completed', False), ('restored_methods', ['flr'])]:
            wrong = json.loads(json.dumps(record)); wrong['reset'][key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                lifecycle.validate_action(wrong, 'function-reset', pci)
        wrong = json.loads(json.dumps(record)); wrong['before']['reset_capabilities']['flr'] = False
        with self.assertRaises(RuntimeError): lifecycle.validate_action(wrong, 'function-reset', pci)

    def test_guest_reboot_or_other_device_changes_fail_lifecycle(self):
        for key, value in [('boot_id', 'new-boot'), ('other_pci', {}), ('other_network', {})]:
            wrong = guest_environment(); wrong[key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                lifecycle.stable_environment(guest_environment(), wrong)
        for value in (None, {}, {'boot_id': 'present'}):
            with self.assertRaises(RuntimeError): lifecycle.stable_environment(value, value)

    def test_reset_cycles_alternate_endpoints_and_keep_rebind_independent(self):
        cases = lifecycle.case_plan(['unbind-rebind', 'function-reset'], 3)
        self.assertEqual(len(cases), 8)
        self.assertEqual([c['action'] for c in cases[:2]], ['unbind-rebind'] * 2)
        self.assertEqual([(c['cycle'], c['machine']) for c in cases[2:]],
                         [(cycle, machine) for cycle in (1, 2, 3) for machine in run.acceptance.MACHINES])
        for invalid in (0, -1, 101, True, '3'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                lifecycle.case_plan(['function-reset'], invalid)

    def test_repeated_reset_orchestration_checks_peer_and_aborts_on_peer_reboot(self):
        class Runner:
            def __init__(self, reboot_peer=False):
                self.report, self.resets, self.reboot_peer = {}, 0, reboot_peer
                self.drivers = dict.fromkeys(run.acceptance.MACHINES, 'mlx5_core')
            def save(self): pass
            def vm_command(self, *args): pass
            def discover(self, machine): return ports()[machine]
            def wait_subnet(self, *args): return ports()
            def state(self, machine):
                driver = self.drivers[machine]
                return dict(pci='0000:09:00.0', driver=driver, reset_exists=True,
                            reset_methods=['flr', 'bus'], function_reset='flr', reset_capabilities={'flr': True},
                            infiniband_devices=['ibp9s0'] if driver else [])
            def shell(self, machine, label, *args, **kwargs):
                if '/tmp/ib-upstream-lifecycle.py' not in args:
                    return ''
                operation = args[args.index('/tmp/ib-upstream-lifecycle.py') + 1]
                before = self.state(machine)
                if operation == 'unbind': self.drivers[machine] = None
                elif operation == 'bind': self.drivers[machine] = 'mlx5_core'
                elif operation == 'function-reset': self.resets += 1
                environment = guest_environment()
                if self.reboot_peer and self.resets and machine == 'infiniband-b':
                    environment['boot_id'] = 'peer-rebooted'
                return json.dumps(dict(action=operation, before=before, after=self.state(machine), completed=True,
                    reset=dict(requested_method='flr', selected_methods=['flr'], reset_write_completed=True,
                               restored_methods=['flr', 'bus']),
                    environment_before=environment, environment_after=environment))
        with patch.object(run.acceptance, 'check_probe_image', return_value={}), \
                patch.object(lifecycle, 'checked_transfers') as transfers, \
                patch.object(lifecycle, 'stop_sm'), patch.object(lifecycle, 'start_sm'):
            runner = Runner()
            lifecycle.qualify(runner, ['function-reset'], ports(), reset_cycles=3)
            report = runner.report['lifecycle']
            self.assertEqual((report['status'], runner.resets, transfers.call_count), ('passed', 6, 7))
            self.assertTrue(all(len(case['actions']) == 3 and len(case['peer_checks']) == 3
                                and case['status'] == 'passed' for case in report['cases']))
            runner = Runner(reboot_peer=True)
            with self.assertRaisesRegex(RuntimeError, 'Guest rebooted'):
                lifecycle.qualify(runner, ['function-reset'], ports(), reset_cycles=3)
            self.assertEqual(runner.resets, 1)
            self.assertEqual(runner.report['lifecycle']['status'], 'failed')
            self.assertEqual([case['status'] for case in runner.report['lifecycle']['cases']],
                             ['failed'] + ['not_run'] * 5)

    def test_payload_failure_cannot_become_recovered_lifecycle(self):
        class Runner:
            def save(self): pass
            def pair(self, label, server, client, port, server_args, client_args, check):
                scenario = server_args[-2]
                check(json.dumps(dict(scenario=scenario, role='client', status='passed')), 'client')
        records = []
        with patch.object(perftest, 'stop_unit') as stop:
            with self.assertRaises(RuntimeError):
                lifecycle.checked_transfers(Runner(), 'phase', ports(), records)
        self.assertEqual(records[0]['status'], 'failed')
        self.assertEqual(stop.call_count, 2)

    def test_bidirectional_content_checks_require_both_endpoint_results(self):
        class Runner:
            def save(self): pass
            def pair(self, label, server, client, port, server_args, client_args, check):
                for role in ('client', 'server'):
                    check(json.dumps(dict(scenario=server_args[-2], role=role, status='passed',
                                          bytes=1024, completion_status=0)), role)
        records = []
        with patch.object(perftest, 'stop_unit'):
            lifecycle.checked_transfers(Runner(), 'phase', ports(), records)
        self.assertEqual(len(records), 6)
        self.assertTrue(all(r['status'] == 'passed' and len(r['endpoint_results']) == 2 for r in records))


class LifecycleGuestTests(unittest.TestCase):
    def test_capability_parser_reads_hardware_bits_and_rejects_malformed_chain(self):
        config = bytearray(256)
        config[6] = 0x10; config[0x34] = 0x40
        config[0x40] = 0x10; config[0x41] = 0x80
        config[0x47] = 0x10  # PCI_EXP_DEVCAP_FLR = bit 28.
        config[0x80] = 0x13; config[0x83] = 0x02
        self.assertEqual(lifecycle_guest.reset_capabilities(config), {'flr': True, 'af_flr': True})
        config[0x47] = config[0x83] = 0
        self.assertEqual(lifecycle_guest.reset_capabilities(config), {'flr': False, 'af_flr': False})
        config[0x81] = 0x40
        with self.assertRaisesRegex(RuntimeError, 'cyclic'):
            lifecycle_guest.reset_capabilities(config)
        with self.assertRaisesRegex(RuntimeError, '256 bytes'):
            lifecycle_guest.reset_capabilities(config[:64])
        config[0x81] = 0xfc; config[0xfc] = 0x10
        with self.assertRaisesRegex(RuntimeError, 'Truncated'):
            lifecycle_guest.reset_capabilities(config)

    def test_reset_selects_only_flr_then_restores_methods(self):
        before = dict(driver=None, reset_exists=True, function_reset='flr',
                      reset_methods=['flr', 'bus'], reset_capabilities={'flr': True})
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory)
            (device / 'reset_method').write_text('flr bus'); (device / 'reset').write_text('')
            result = lifecycle_guest.function_reset(device, before)
            self.assertEqual(result, dict(requested_method='flr', selected_methods=['flr'],
                                         reset_write_completed=True, restored_methods=['flr', 'bus']))
            self.assertEqual((device / 'reset_method').read_text(), 'flr bus')
            self.assertEqual((device / 'reset').read_text(), '1')
            for update in ({'driver': 'mlx5_core'}, {'function_reset': 'bus'}, {'reset_exists': False},
                           {'reset_capabilities': {'flr': False}}):
                (device / 'reset').write_text('')
                with self.subTest(update=update), self.assertRaises(RuntimeError):
                    lifecycle_guest.function_reset(device, dict(before, **update))
                self.assertEqual((device / 'reset').read_text(), '')

    def test_reset_readback_failure_never_writes_reset_and_restores_preference(self):
        before = dict(driver=None, reset_exists=True, function_reset='flr',
                      reset_methods=['flr', 'bus'], reset_capabilities={'flr': True})
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory)
            (device / 'reset_method').write_text('flr bus'); (device / 'reset').write_text('')
            with patch.object(Path, 'read_text', return_value='flr bus'):
                with self.assertRaisesRegex(RuntimeError, 'only the requested'):
                    lifecycle_guest.function_reset(device, before)
            self.assertEqual((device / 'reset').read_text(), '')
            self.assertEqual((device / 'reset_method').read_text(), 'flr bus')

    def test_failed_reset_restores_preference_and_does_not_pass(self):
        before = dict(driver=None, reset_exists=True, function_reset='flr',
                      reset_methods=['flr', 'bus'], reset_capabilities={'flr': True})
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory)
            (device / 'reset_method').write_text('flr bus'); (device / 'reset').mkdir()
            with self.assertRaises(OSError): lifecycle_guest.function_reset(device, before)
            self.assertEqual((device / 'reset_method').read_text(), 'flr bus')


class ClientSelectionTests(unittest.TestCase):
    def test_explicit_client_still_requires_matching_daemon_and_state(self):
        client = '/disposable/checkout/build/bin/vm'
        with patch.object(run.acceptance.platform, 'system', return_value='Linux'), \
                patch.object(run.acceptance.platform, 'machine', return_value='x86_64'), \
                patch.object(run.acceptance.os, 'access', return_value=True), \
                patch.object(run.acceptance.shutil, 'which', return_value=client) as which, \
                patch.object(run.acceptance.subprocess, 'run') as command, \
                patch.object(Path, 'samefile', return_value=True) as samefile:
            command.side_effect = [Mock(stdout='123\n'), Mock(stdout='VM_STATE_DIR=/disposable/state\n')]
            with patch.dict(run.acceptance.os.environ, {'VM_STATE_DIR': '/disposable/state'}):
                self.assertEqual(run.acceptance.require_host(Path(client)), client)
            which.assert_called_once_with(client)
            samefile.assert_called_once_with(client)
            command.side_effect = [Mock(stdout='123\n')]
            samefile.return_value = False
            with self.assertRaisesRegex(RuntimeError, 'does not match'):
                run.acceptance.require_host(Path(client))
            samefile.return_value = True
            command.side_effect = [Mock(stdout='123\n'), Mock(stdout='VM_STATE_DIR=/disposable/state\n')]
            with patch.dict(run.acceptance.os.environ, {'VM_STATE_DIR': '/wrong-state'}), \
                    self.assertRaisesRegex(RuntimeError, 'Export VM_STATE_DIR'):
                run.acceptance.require_host(Path(client))


if __name__ == '__main__':
    unittest.main()
