# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Driver and PCI lifecycle qualification using payload-checked verbs traffic."""
import hashlib
import json
from pathlib import Path

import acceptance
import perftest

HERE = Path(__file__).resolve().parent


def stable_identities(before, after):
    for machine in acceptance.MACHINES:
        for key in ('node_guid', 'port_guid', 'gid'):
            if before[machine][key] != after[machine][key]:
                raise RuntimeError(f'{machine} changed its {key} after lifecycle recovery')
        if after[machine]['state'] != '4: ACTIVE' or after[machine]['physical_state'] != '5: LinkUp':
            raise RuntimeError(f'{machine} did not regain an active link')
    if after['infiniband-a']['lid'] == after['infiniband-b']['lid']:
        raise RuntimeError('Recovered endpoints have duplicate LIDs')


def validate_action(record, action, pci):
    if record.get('action') != action or record.get('completed') is not True:
        raise RuntimeError('Lifecycle helper did not report a completed requested action')
    before, after = record.get('before', {}), record.get('after', {})
    if before.get('pci') != pci or after.get('pci') != pci:
        raise RuntimeError('Lifecycle action changed the PCI function identity')
    if action == 'unbind' and (before.get('driver') != 'mlx5_core' or after.get('driver') is not None or after.get('infiniband_devices')):
        raise RuntimeError('Unbind did not remove the driver and HCA interfaces')
    if action == 'bind' and (before.get('driver') is not None or after.get('driver') != 'mlx5_core' or len(after.get('infiniband_devices', [])) != 1):
        raise RuntimeError('Bind did not create one HCA with the stock driver')
    if action == 'function-reset' and (before.get('driver') is not None or after.get('driver') is not None or before.get('function_reset') not in ('flr', 'af_flr')):
        raise RuntimeError('PCI function reset lacks an unbound function and an explicit FLR method')
    if action == 'function-reset':
        method, reset = before['function_reset'], record.get('reset', {})
        if (before.get('reset_capabilities', {}).get(method) is not True
                or after.get('reset_capabilities', {}).get(method) is not True
                or reset.get('requested_method') != method or reset.get('selected_methods') != [method]
                or reset.get('reset_write_completed') is not True
                or reset.get('restored_methods') != before.get('reset_methods')
                or after.get('reset_methods') != before.get('reset_methods')):
            raise RuntimeError('PCI function reset lacks capability, exclusive method selection, or completion evidence')
    stable_environment(record.get('environment_before'), record.get('environment_after'))
    return record


def stable_environment(before, after):
    if (not isinstance(before, dict) or not before.get('boot_id')
            or not before.get('other_pci') or not before.get('other_network')):
        raise RuntimeError('Missing guest boot identity or unrelated PCI/network evidence')
    if before != after:
        raise RuntimeError('Guest rebooted or unrelated PCI/network state changed during lifecycle action')


def case_plan(actions, reset_cycles):
    if isinstance(reset_cycles, bool) or not isinstance(reset_cycles, int) or not 1 <= reset_cycles <= 100:
        raise ValueError('Function-reset cycles must be an integer from 1 through 100')
    return [dict(action=action, machine=machine, cycle=cycle, status='not_run')
            for action in actions for cycle in range(1, (reset_cycles if action == 'function-reset' else 1) + 1)
            for machine in acceptance.MACHINES]


def stop_sm(run, label):
    # Confirm the SM has released its UMAD interface before removing either HCA.
    script = ('timeout --kill-after=3s 15s systemctl stop vmctl-infiniband-sm.service; '
              'state=$(systemctl show --property=ActiveState --value vmctl-infiniband-sm.service); '
              '[ "$state" = inactive ] || [ "$state" = failed ]; '
              'pid=$(systemctl show --property=MainPID --value vmctl-infiniband-sm.service); '
              '[ "$pid" = 0 ]; printf "SM_STOPPED state=%s pid=%s\\n" "$state" "$pid"')
    text = run.shell('infiniband-a', label + '-stop-sm', 'sudo', 'sh', '-ceu', script, timeout=25)
    if 'SM_STOPPED ' not in text or 'pid=0' not in text:
        raise RuntimeError('OpenSM shutdown evidence is incomplete')
    return text.strip()


def start_sm(run, label, ports):
    # A new unit execution gives a fresh SUBNET UP record, not an old sweep.
    run.shell('infiniband-a', label + '-clear-sm-log', 'sudo', 'truncate', '-s', '0', '/tmp/infiniband-opensm.log')
    run.shell('infiniband-a', label + '-start-sm', 'sudo', 'systemd-run', '--collect', '--unit=vmctl-infiniband-sm',
              '--property=RuntimeMaxSec=7200', '/usr/sbin/opensm', '--guid', ports['infiniband-a']['port_guid'],
              '--log_file', '/tmp/infiniband-opensm.log', '--console', 'off')


def checked_transfers(run, phase, ports, results):
    for server, client in (acceptance.MACHINES, tuple(reversed(acceptance.MACHINES))):
        for scenario in ('write', 'read', 'ud'):
            label = f'{phase}-{scenario}-{server[-1]}-{client[-1]}'
            record = dict(name=label, scenario=scenario, server=server, client=client,
                          status='running', endpoint_results={})
            results.append(record)
            units = {role: f'ib-lifecycle-{label}-{role}.service' for role in ('server', 'client')}
            def command(role, machine):
                return ['systemd-run', '--quiet', '--wait', '--pipe', '--collect', '--unit=' + units[role],
                        '--property=RuntimeMaxSec=50s', 'timeout', '--kill-after=5s', '40s',
                        'ib-conformance', role, ports[machine]['device'], scenario, '18516']
            def check(text, role):
                record['endpoint_results'][role] = acceptance.check_conformance(text, scenario, role)
            try:
                run.pair(label, server, client, 18516, command('server', server), command('client', client), check)
                if set(record['endpoint_results']) != {'server', 'client'}:
                    raise RuntimeError('Missing payload-check evidence from one endpoint')
                record['status'] = 'passed'
            except BaseException as error:
                record.update(status='failed', error=str(error))
                raise
            finally:
                cleanup_errors = []
                for role, machine in (('server', server), ('client', client)):
                    try:
                        perftest.stop_unit(run, machine, units[role], label + '-' + role)
                    except Exception as error:
                        cleanup_errors.append(str(error))
                if cleanup_errors:
                    record.update(status='failed', cleanup_errors=cleanup_errors)
                run.save()
                if cleanup_errors:
                    raise RuntimeError('Cannot confirm lifecycle payload-probe cleanup: ' + '; '.join(cleanup_errors))
    return results


def qualify(run, actions, ports, reset_cycles=3):
    report = run.report['lifecycle'] = dict(status='running', baseline_ports=ports,
        cases=case_plan(actions, reset_cycles), function_reset_cycles=reset_cycles, baseline_guests={},
        scope='Quiesced driver unbind/rebind and explicit PCI function reset; repeated cycles, stable guest/PCI/GUID identities, and bidirectional payload-checked READ/WRITE/UD recovery. Does not qualify live-driver reset or uninterrupted Ethernet traffic')
    run.report.setdefault('probe_images', {})
    expected = hashlib.sha256((HERE.parent / 'guest/conformance.c').read_bytes()).hexdigest()
    for machine in acceptance.MACHINES:
        manifest = run.shell(machine, machine + '-lifecycle-probe-manifest', 'cat', '/usr/local/share/infiniband-fixture/conformance.sha256')
        binary = run.shell(machine, machine + '-lifecycle-probe-binary', 'sha256sum', '/usr/local/bin/ib-conformance')
        run.report['probe_images'][machine] = acceptance.check_probe_image(manifest, binary, expected)
        run.vm_command(machine + '-copy-lifecycle-helper', 'cp', str(HERE / 'lifecycle_guest.py'), machine + ':/tmp/ib-upstream-lifecycle.py')
        guest = json.loads(run.shell(machine, machine + '-lifecycle-baseline', 'sudo', 'python3',
            '/tmp/ib-upstream-lifecycle.py', 'discover', '--device', ports[machine]['device']))
        stable_environment(guest.get('environment_before'), guest.get('environment_after'))
        report['baseline_guests'][machine] = guest
    report['baseline_transfers'] = []
    checked_transfers(run, 'lifecycle-before', ports, report['baseline_transfers'])
    for index, case in enumerate(report['cases'], 1):
        machine, action = case['machine'], case['action']
        label = f'lifecycle-{index:02d}-{action}-{machine[-1]}'
        case['status'] = 'running'
        try:
            discovered = json.loads(run.shell(machine, label + '-discover-pci', 'sudo', 'python3',
                '/tmp/ib-upstream-lifecycle.py', 'discover', '--device', ports[machine]['device']))
            capability = discovered['after']
            case['capability'] = capability
            if action == 'function-reset' and (not capability['reset_exists'] or not capability['function_reset']):
                case.update(status='unqualified', reason='No explicit PCI FLR/AF-FLR sysfs capability; no reset was performed')
                run.save()
                continue
            environment = discovered['environment_after']
            stable_environment(environment, discovered['environment_before'])
            stable_environment(report['baseline_guests'][machine]['environment_after'], environment)
            case['baseline_environment'] = environment
            before_sm = run.shell('infiniband-a', label + '-opensm-before', 'sudo', 'cat', '/tmp/infiniband-opensm.log')
            case['sm_before_sha256'] = hashlib.sha256(before_sm.encode()).hexdigest()
            case['sm_stopped'] = stop_sm(run, label)
            pci = capability['pci']
            case['actions'] = []
            case['peer_checks'] = []
            peer = next(name for name in acceptance.MACHINES if name != machine)
            peer_baseline = report['baseline_guests'][peer]
            sequence = ['unbind', 'bind'] if action == 'unbind-rebind' else ['unbind', 'function-reset', 'bind']
            for operation in sequence:
                result = json.loads(run.shell(machine, label + '-' + operation, 'sudo', 'timeout', '--kill-after=5s', '45s',
                    'python3', '/tmp/ib-upstream-lifecycle.py', operation, '--pci', pci, timeout=55))
                case['actions'].append(validate_action(result, operation, pci))
                stable_environment(environment, result['environment_after'])
                peer_now = json.loads(run.shell(peer, label + '-' + operation + '-peer', 'sudo', 'python3',
                    '/tmp/ib-upstream-lifecycle.py', 'discover', '--pci', peer_baseline['after']['pci']))
                stable_environment(peer_baseline['environment_after'], peer_now.get('environment_after'))
                if peer_now.get('after') != peer_baseline['after']:
                    raise RuntimeError('Peer PCI function or driver binding changed during lifecycle action')
                case['peer_checks'].append(dict(after_action=operation, machine=peer, observation=peer_now))
                run.save()
            discovered_ports = {name: run.discover(name) for name in acceptance.MACHINES}
            start_sm(run, label, discovered_ports)
            active = run.wait_subnet(label)
            stable_identities(report['baseline_ports'], active)
            case['recovered_ports'] = active
            case['transfers'] = []
            checked_transfers(run, label, active, case['transfers'])
            case['status'] = 'passed'
            ports = active
            run.save()
        except BaseException as error:
            case.update(status='failed', error=str(error))
            report['status'] = 'failed'
            run.save()
            raise
    report['status'] = 'passed' if all(case['status'] == 'passed' for case in report['cases']) else 'unqualified'
    run.save()
    return ports
