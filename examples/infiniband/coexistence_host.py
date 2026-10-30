#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Own the two bounded guest Ethernet streams within the extended IB fixture."""
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import time

GUEST = Path(__file__).with_name('coexistence.py')
SPEC = importlib.util.spec_from_file_location('infiniband_ethernet_guest', GUEST)
GUEST_MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GUEST_MODULE)
ENDPOINTS, SIZES = GUEST_MODULE.ENDPOINTS, GUEST_MODULE.SIZES
MACHINES = {'a': 'infiniband-eth-a', 'b': 'infiniband-eth-b'}
REMOTE_HELPER = '/tmp/infiniband-coexistence.py'
PORT = 18590
READ_JSON = ('import pathlib,sys; p=pathlib.Path(sys.argv[1]); '
             'print(p.read_text() if p.is_file() else "null")')


def utc():
    return datetime.now(timezone.utc).isoformat()


def valid_setup(value, role):
    if not isinstance(value, dict):
        raise RuntimeError(f'Ethernet {role}: setup did not return an object')
    wanted = dict(ENDPOINTS[role], role=role, driver='mlx5_core', status='configured')
    if any(value.get(key) != expected for key, expected in wanted.items()):
        raise RuntimeError(f'Ethernet {role}: wrong setup identity: {value!r}')
    if not re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]', str(value.get('pci', ''))):
        raise RuntimeError(f'Ethernet {role}: missing PCI function identity')
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}', str(value.get('interface', ''))):
        raise RuntimeError(f'Ethernet {role}: missing interface identity')
    if not isinstance(value.get('kernel'), str) or not value['kernel']:
        raise RuntimeError(f'Ethernet {role}: missing stock-kernel identity')
    return value


def valid_progress(value, role, setup, statuses, connected=True):
    if not isinstance(value, dict):
        raise RuntimeError(f'Ethernet {role}: progress did not return an object')
    for key in ('role', 'mac', 'address', 'peer', 'pci', 'driver', 'interface'):
        if value.get(key) != setup[key]:
            raise RuntimeError(f'Ethernet {role}: progress changed {key}: {value.get(key)!r}')
    if value.get('mode') != ('client' if role == 'a' else 'server'):
        raise RuntimeError(f'Ethernet {role}: wrong stream mode')
    if value.get('status') not in statuses:
        raise RuntimeError(f'Ethernet {role}: stream failed or stopped unexpectedly: {value!r}')
    for field in ('rounds', 'tx_bytes', 'rx_bytes'):
        if type(value.get(field)) is not int or value[field] < 0:
            raise RuntimeError(f'Ethernet {role}: invalid {field}')
    complete, partial = divmod(value['rounds'], len(SIZES))
    expected_bytes = complete * sum(SIZES) + sum(SIZES[:partial])
    if value['tx_bytes'] != expected_bytes or value['rx_bytes'] != expected_bytes:
        raise RuntimeError(f'Ethernet {role}: byte totals do not match completed rounds')
    for field in ('tx_sha256', 'rx_sha256'):
        if not re.fullmatch(r'[0-9a-f]{64}', str(value.get(field, ''))):
            raise RuntimeError(f'Ethernet {role}: invalid {field}')
    for field in ('started', 'updated'):
        try:
            stamp = datetime.fromisoformat(value[field])
            if stamp.tzinfo is None:
                raise ValueError('timestamp has no timezone')
        except (ValueError, KeyError, TypeError) as error:
            raise RuntimeError(f'Ethernet {role}: invalid {field} timestamp') from error
    if connected:
        local, peer = value.get('local_endpoint'), value.get('peer_endpoint')
        if (value.get('bound_interface') != setup['interface'] or
                not isinstance(local, list) or len(local) != 2 or local[0] != setup['address'] or
                not isinstance(peer, list) or len(peer) != 2 or peer[0] != setup['peer'] or
                type(local[1]) is not int or not 0 < local[1] <= 65535 or
                type(peer[1]) is not int or not 0 < peer[1] <= 65535 or
                (peer[1] if role == 'a' else local[1]) != PORT):
            raise RuntimeError(f'Ethernet {role}: socket does not use its dedicated interface/endpoints')
    return value


def valid_final(results, setup):
    if not isinstance(results, dict) or set(results) != set(MACHINES):
        raise RuntimeError('Ethernet final evidence must contain both endpoint results')
    for role in MACHINES:
        valid_progress(results[role], role, setup[role], {'passed'})
        if results[role]['rounds'] <= 0:
            raise RuntimeError(f'Ethernet {role}: no verified traffic')
    a, b = results['a'], results['b']
    if a['tx_sha256'] == a['rx_sha256']:
        raise RuntimeError('Ethernet directions unexpectedly have identical payload digests')
    for forward, reverse in (('rounds', 'rounds'), ('tx_bytes', 'rx_bytes'),
                             ('rx_bytes', 'tx_bytes'), ('tx_sha256', 'rx_sha256'),
                             ('rx_sha256', 'tx_sha256')):
        if a[forward] != b[reverse]:
            raise RuntimeError(f'Ethernet final results disagree: a.{forward} != b.{reverse}')
    return results


class Ethernet:
    def __init__(self, run):
        self.run = run
        self.processes, self.streams, self.records, self.setup = {}, {}, {}, {}
        self.last_rounds = {role: 0 for role in MACHINES}
        token = secrets.token_hex(6)
        self.paths = {name: f'/tmp/infiniband-ethernet-{token}-{name}.json'
                      for name in ('ready', 'status', 'stop')}
        self.state = {'status': 'starting', 'checkpoints': [], 'paths': self.paths}
        run.report['ethernet'] = self.state

    def _failed(self, error):
        self.state.update(status='failed', error=str(error))

    def _alive(self):
        for role, process in self.processes.items():
            code = process.poll()
            if code is not None:
                self.records[role]['exit_code'] = code
                raise RuntimeError(f'{MACHINES[role]} Ethernet stream exited {code}; '
                                   f'see {self.records[role]["log"]}')

    def _json(self, role, name, label, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f'Ethernet {label}: status collection exceeded its deadline')
        text = self.run.shell(MACHINES[role], f'ethernet-{label}-{role}', 'sudo', 'python3',
                              '-c', READ_JSON, self.paths[name], timeout=min(5, remaining))
        try:
            return json.loads(text)
        except (ValueError, TypeError) as error:
            raise RuntimeError(f'Ethernet {label}/{role}: malformed guest evidence') from error

    def _launch(self, role):
        mode = 'client' if role == 'a' else 'server'
        args = [self.run.vm, 'shell', MACHINES[role], '--', 'sudo', 'timeout', '1900',
                'python3', REMOTE_HELPER, mode, role, '--seconds', '1800', '--port', str(PORT),
                '--ready-file', self.paths['ready'], '--status-file', self.paths['status']]
        if role == 'a':
            args += ['--stop-file', self.paths['stop']]
        path = self.run.output / f'ethernet-{role}-stream.log'
        record = {'name': f'ethernet-{role}-stream', 'argv': args, 'timeout_seconds': 1900,
                  'timeout_scope': 'guest-timeout-command', 'guest_deadline_seconds': 1800,
                  'log': path.name, 'started': utc()}
        self.records[role] = record
        self.run.report['commands'].append(record)
        self.streams[role] = path.open('w')
        try:
            self.processes[role] = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                                    stdout=self.streams[role], stderr=subprocess.STDOUT,
                                                    start_new_session=True)
        except OSError as error:
            record.update(status='launch_failed', error=str(error))
            raise

    def start(self):
        try:
            if self.setup or self.processes:
                raise RuntimeError('Ethernet controller cannot start the same streams twice')
            for role, machine in MACHINES.items():
                self.run.vm_command(f'ethernet-copy-{role}', 'cp', str(GUEST),
                                    f'{machine}:{REMOTE_HELPER}', timeout=30)
                result = self.run.shell(machine, f'ethernet-setup-{role}', 'sudo', 'python3',
                                        REMOTE_HELPER, 'setup', role, timeout=90)
                self.setup[role] = valid_setup(json.loads(result), role)
            self.state['setup'] = self.setup
            self._launch('b')
            deadline = time.monotonic() + 20
            while True:
                self._alive()
                ready = self._json('b', 'ready', 'server-ready', deadline)
                if ready is not None:
                    valid_progress(ready, 'b', self.setup['b'], {'ready'}, connected=False)
                    break
                time.sleep(min(.2, max(0, deadline - time.monotonic())))
            self._launch('a')
            self.checkpoint('started')
            self.state['status'] = 'running'
        except BaseException as error:
            self._failed(error)
            raise

    def checkpoint(self, label):
        safe_label = re.sub(r'[^A-Za-z0-9_-]', '-', label)[:80]
        entry = {'label': label, 'started': utc(), 'status': 'running'}
        self.state['checkpoints'].append(entry)
        deadline = time.monotonic() + 10
        try:
            if set(self.processes) != set(MACHINES):
                raise RuntimeError('Both Ethernet streams must be started before a checkpoint')
            while True:
                self._alive()
                observed = {role: self._json(role, 'status', safe_label, deadline) for role in MACHINES}
                entry['endpoints'] = observed
                for role, value in observed.items():
                    if value is not None:
                        connected = (isinstance(value, dict) and type(value.get('rounds')) is int
                                     and value['rounds'] > 0)
                        valid_progress(value, role, self.setup[role], {'ready', 'running'}, connected)
                if all(value is not None and value['rounds'] > self.last_rounds[role]
                       for role, value in observed.items()):
                    self._alive()
                    self.last_rounds = {role: value['rounds'] for role, value in observed.items()}
                    entry.update(status='passed', finished=utc())
                    return observed
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'Ethernet {label}: both streams must advance within 10s')
                time.sleep(min(.2, max(0, deadline - time.monotonic())))
        except BaseException as error:
            entry.update(status='failed', error=str(error), finished=utc())
            self._failed(error)
            raise

    def finish(self):
        try:
            if set(self.processes) != set(MACHINES) or self.state['status'] != 'running':
                raise RuntimeError('Both Ethernet streams must be running before finish')
            self._alive()
            self.run.shell(MACHINES['a'], 'ethernet-finish', 'sudo', 'touch', '--',
                           self.paths['stop'], timeout=10)
            deadline = time.monotonic() + 30
            for role, process in self.processes.items():
                code = process.wait(timeout=max(.01, deadline - time.monotonic()))
                self.records[role].update(exit_code=code, finished=utc())
                if code != 0:
                    raise RuntimeError(f'{MACHINES[role]} Ethernet stream exited {code}; '
                                       f'see {self.records[role]["log"]}')
            results = {role: self._json(role, 'status', 'final', deadline) for role in MACHINES}
            self.state['final'] = results
            valid_final(results, self.setup)
            self.state.update(status='passed', finished=utc())
            return results
        except BaseException as error:
            self._failed(error)
            raise

    def close(self):
        errors = []
        for role, process in self.processes.items():
            try:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass  # The owned process group exited between poll and signal.
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait(timeout=5)
                    self.records[role]['canceled'] = True
                self.records[role].update(exit_code=process.returncode, finished=utc())
            except (OSError, subprocess.SubprocessError) as error:
                errors.append(f'{MACHINES[role]}: {error}')
        for stream in self.streams.values():
            try:
                stream.close()
            except OSError as error:
                errors.append(str(error))
        if errors:
            self.state['cleanup_errors'] = errors
            failure = RuntimeError('Ethernet process cleanup failed: ' + '; '.join(errors))
            self._failed(failure)
            raise failure
