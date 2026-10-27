#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Fulfill DPF's external reboot contract using real, fixture-owned VM boots."""
import argparse
import datetime
import json
import os
import pathlib
import shlex
import signal
import subprocess
import sys
import time

from dpf_poll import PendingObservation, detail, retry_read, retryable_read

NAMESPACE = 'dpf-operator-system'
ANNOTATION = 'provisioning.dpu.nvidia.com/dpunode-external-reboot-required'
PAIRS = {'worker1': ('dpf-stock-host-1', 'dpf-stock-dpu-1'),
         'worker2': ('dpf-stock-host-2', 'dpf-stock-dpu-2')}


def requested(node):
    return (((node.get('metadata') or {}).get('annotations') or {}).get(ANNOTATION) == 'true'
            and 'external' in ((node.get('spec') or {}).get('nodeRebootMethod') or {})
            and any(c.get('type') == 'DPUNodeRebootInProgress' and c.get('status') == 'True'
                    and c.get('reason') == 'WaitForExternalReboot'
                    for c in ((node.get('status') or {}).get('conditions') or [])))


def timestamp(value):
    if not isinstance(value, str) or not value:
        raise PendingObservation('DPU agent startup time is missing; reboot cannot be verified')
    try:
        parsed = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as error:
        raise PendingObservation(f'DPU agent startup time is malformed: {value!r}') from error
    if parsed.tzinfo is None:
        raise PendingObservation(f'DPU agent startup time has no timezone: {value!r}')
    return parsed


class VMControl:
    def run(self, *args, timeout=120):
        result = subprocess.run(['vm', *args], check=True, capture_output=True,
                                text=True, timeout=timeout)
        return result.stdout.strip()

    def kube(self, *args):
        return self.run('shell', 'dpf-stock-management', '--', 'sudo', 'kubectl',
                        '--kubeconfig=/etc/kubernetes/admin.conf', '--request-timeout=30s',
                        '-n', NAMESPACE, *args)

    def objects(self, kind):
        return json.loads(self.kube('get', kind, '-o', 'json'))['items']

    def inspect(self, machine):
        return json.loads(self.run('inspect', machine))

    def boot_id(self, machine):
        return self.run('shell', machine, '--', 'cat', '/proc/sys/kernel/random/boot_id', timeout=20)

    def serial_boot_id(self, host, wait_cloud_init=False, check_bootstrap=False):
        helper = pathlib.Path(__file__).with_name('serial-boot-id.py')
        self.run('cp', str(helper), host + ':/tmp/rshim-serial-boot-id.py')
        flags = ['--wait-cloud-init'] if wait_cloud_init else []
        if check_bootstrap:
            flags.append('--check-bootstrap')
        return self.run('shell', host, '--', 'sudo', 'python3',
                        '/tmp/rshim-serial-boot-id.py', *flags, timeout=190)

    def acknowledge(self, node):
        # Metadata only: the released controller owns all readiness/status.
        pointer = ANNOTATION.replace('~', '~0').replace('/', '~1')
        patch = [
            {'op': 'test', 'path': '/metadata/uid', 'value': node['metadata']['uid']},
            {'op': 'test', 'path': '/metadata/annotations/' + pointer, 'value': 'true'},
            {'op': 'remove', 'path': '/metadata/annotations/' + pointer},
        ]
        self.kube('patch', 'dpunode', node['metadata']['name'], '--type=json',
                  '-p', json.dumps(patch, separators=(',', ':')))


def reboot_input(node, dpus, legacy_serial=False):
    metadata = node.get('metadata') or {}
    name = metadata.get('name')
    if name not in PAIRS or metadata.get('namespace') != NAMESPACE:
        raise ValueError(f'external reboot target is outside this fixture: {name}')
    if not requested(node):
        raise ValueError(f'{name} has no ready external reboot request')
    owned = [dpu for dpu in dpus if (dpu.get('spec') or {}).get('dpuNodeName') == name]
    if len(owned) > 1:
        raise ValueError(f'{name} has multiple DPUs; external reboot ownership is ambiguous')
    if not owned or (owned[0].get('status') or {}).get('phase') != 'Rebooting':
        raise PendingObservation(f'{name} must have exactly one DPU in Rebooting phase')
    dpu = owned[0]
    if not metadata.get('uid') or not (dpu.get('metadata') or {}).get('uid'):
        raise PendingObservation(f'{name}: controller object identity is incomplete')
    if not legacy_serial:
        agent = dpu['status'].get('agentStatus') or {}
        if agent.get('rebootMethod') and agent['rebootMethod'] != 'SystemLevelReset':
            raise ValueError(f'{name}: expected SystemLevelReset, got {agent["rebootMethod"]!r}')
        if not agent.get('lastStartupTime') or not agent.get('rebootMethod'):
            raise PendingObservation(f'{name}: DPU agent reboot evidence is incomplete')
        timestamp(agent['lastStartupTime'])
    return dpu


def watch_once(control, record, timeout=600, legacy_serial=False):
    nodes = retry_read(lambda: control.objects('dpunode'),
                       deadline=time.monotonic() + timeout, description='Read DPUNode requests')
    for node in nodes:
        if not requested(node):
            continue
        metadata = node.get('metadata') or {}
        name, uid = metadata.get('name'), metadata.get('uid')
        if name not in PAIRS or metadata.get('namespace') != NAMESPACE:
            raise ValueError(f'external reboot target is outside this fixture: {name}')

        def snapshot():
            current = next((item for item in control.objects('dpunode')
                            if (item.get('metadata') or {}).get('name') == name), None)
            if current is None or not requested(current):
                return None
            current_uid = (current.get('metadata') or {}).get('uid')
            if uid and current_uid and current_uid != uid:
                return None  # The original request was deleted/replaced.
            dpus = control.objects('dpu')
            reboot_input(current, dpus, legacy_serial)
            return current, dpus

        ready = retry_read(snapshot, deadline=time.monotonic() + timeout,
                           description=f'{name}: wait for DPU reboot request')
        if ready:
            # Never retry this operation: it contains lifecycle mutations.
            reboot_pair(control, *ready, record, timeout=timeout, legacy_serial=legacy_serial)


def reboot_pair(control, node, dpus, record, timeout=600, legacy_serial=False):
    dpu = reboot_input(node, dpus, legacy_serial)
    name = node['metadata']['name']
    old_startup = (dpu['status'].get('agentStatus') or {}).get('lastStartupTime')
    host_vm, dpu_vm = PAIRS[name]
    read_deadline = time.monotonic() + timeout

    def read(operation, description, deadline=None):
        return retry_read(operation, deadline=read_deadline if deadline is None else deadline,
                          description=description)

    if legacy_serial:
        # v25.10 configures VF networking only after reboot acknowledgement.
        # Its bootstrap service waits for that network, blocking cloud-final.
        # Check installed configuration now; run-upgrade requires cloud-init
        # success after the old baseline is ready and before any Helm upgrade.
        old_dpu_boot = read(lambda: control.serial_boot_id(host_vm, check_bootstrap=True),
                            f'{name}: read installed DPU boot ID')
        if not old_dpu_boot:
            raise ValueError('installed DPU serial boot ID is missing')
    else:
        timestamp(old_startup)
    old_boot = read(lambda: control.boot_id(host_vm), f'{name}: read host boot ID')
    before = read(lambda: control.inspect(dpu_vm), f'{name}: inspect DPU before reboot')
    old_generation = (before.get('runtime') or {}).get('generation')
    event = {'node': name, 'dpu_uid': dpu['metadata']['uid'], 'host_boot_before': old_boot,
             'dpu_generation_before': old_generation, 'agent_startup_before': old_startup}
    if legacy_serial:
        event['dpu_boot_before'] = old_dpu_boot
    record({**event, 'step': 'requested'})
    if legacy_serial:
        if before['state'] != 'stopped':
            control.run('stop', dpu_vm, timeout=360)
    else:
        # The agent publishes SystemLevelReset before its delayed shutdown.
        # The controller's annotation is permission to reboot, not evidence
        # that the guest has already flushed its filesystems and powered off.
        shutdown_deadline = time.monotonic() + timeout
        while before['state'] != 'stopped':
            if time.monotonic() >= shutdown_deadline:
                raise TimeoutError(f'{name}: DPU agent shutdown was not observed; '
                                   f'{dpu_vm} remains {before["state"]}')
            time.sleep(2)
            before = read(lambda: control.inspect(dpu_vm), f'{name}: observe DPU shutdown',
                          deadline=shutdown_deadline)
        record({**event, 'step': 'shutdown_observed'})
    control.run('restart', '--force', host_vm, timeout=360)
    control.run('start', dpu_vm, timeout=360)
    after = read(lambda: control.inspect(dpu_vm), f'{name}: inspect restarted DPU',
                 deadline=time.monotonic() + timeout)
    generation = (after.get('runtime') or {}).get('generation')
    if not generation or generation == old_generation or after['state'] != 'running':
        raise RuntimeError(f'{dpu_vm} has no new running VM generation after reboot')
    deadline = time.monotonic() + timeout
    last_error = None
    last_observation = None
    while time.monotonic() < deadline:
        try:
            new_boot = control.boot_id(host_vm)
            evidence = {}
            if legacy_serial:
                new_dpu_boot = control.serial_boot_id(host_vm)
                dpu_rebooted = bool(new_dpu_boot) and new_dpu_boot != old_dpu_boot
                evidence['dpu_boot_after'] = new_dpu_boot
            else:
                current = next((d for d in control.objects('dpu')
                                if (d.get('metadata') or {}).get('uid') == dpu['metadata']['uid']), None)
                if current is None:
                    raise PendingObservation(f'{name}: original DPU is not present after reboot')
                new_startup = ((current.get('status') or {}).get('agentStatus') or {}).get('lastStartupTime')
                dpu_rebooted = bool(new_startup) and timestamp(new_startup) > timestamp(old_startup)
                evidence['agent_startup_after'] = new_startup
        except (PendingObservation, subprocess.CalledProcessError, subprocess.TimeoutExpired,
                json.JSONDecodeError) as error:
            if not retryable_read(error):
                raise
            diagnostic = detail(error)
            if diagnostic != last_error:
                record({**event, 'step': 'waiting', 'transport_error': diagnostic})
            last_error = diagnostic
        else:
            if new_boot and new_boot != old_boot and dpu_rebooted:
                record({**event, 'step': 'verified', 'host_boot_after': new_boot,
                        'dpu_generation_after': generation, **evidence})
                # A failed patch may already have committed. Surface it rather
                # than repeating a mutation under the read-retry policy.
                control.acknowledge(node)
                record({**event, 'step': 'acknowledged'})
                return
            observation = {'host_boot_after': new_boot,
                           'dpu_generation_after': generation, **evidence}
            if last_error is not None or observation != last_observation:
                record({**event, 'step': 'waiting', 'transport_error': None, **observation})
            last_error = None
            last_observation = observation
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise TimeoutError(f'{name}: host and DPU restarts were not both verified; '
                       f'last observation: {last_observation}; last transport error: {last_error}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifacts', type=pathlib.Path)
    parser.add_argument('--legacy-serial', action='store_true',
                        help='verify DPU boot IDs through serial for the pre-DPUAgent v25.10 baseline')
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(128 + signum))
    os.umask(0o077)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    control = VMControl()
    with (args.artifacts / 'external-reboots.jsonl').open('a') as output:
        def record(event):
            output.write(json.dumps(event, sort_keys=True) + '\n')
            output.flush()
            os.fsync(output.fileno())
            print(f"{event['node']}: external reboot {event['step']}", flush=True)
        while True:
            watch_once(control, record, legacy_serial=args.legacy_serial)
            time.sleep(2)


if __name__ == '__main__':
    try:
        main()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        detail = error.stderr or '(no diagnostic output)'
        if isinstance(detail, bytes):
            detail = detail.decode(errors='replace')
        print('External reboot command failed.', file=sys.stderr)
        print('  command: ' + shlex.join(error.cmd), file=sys.stderr)
        if isinstance(error, subprocess.TimeoutExpired):
            print(f'  timeout: {error.timeout} seconds', file=sys.stderr)
        else:
            print(f'  exit code: {error.returncode}', file=sys.stderr)
        print('  system error: ' + detail.strip()[-2000:], file=sys.stderr)
        sys.exit(1)
    except (TimeoutError, ValueError) as error:
        print(f'External reboot observation failed: {error}', file=sys.stderr)
        sys.exit(1)
