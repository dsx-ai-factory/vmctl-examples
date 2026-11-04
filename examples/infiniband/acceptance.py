#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Run the standalone stock-driver/OpenSM/verbs fixture, then remove it."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time

FIXTURE = Path(__file__).resolve().parent
MACHINES = ('infiniband-a', 'infiniband-b')
STACK = 'infiniband'
SCENARIOS = ('write', 'read', 'ud', 'bad-rkey', 'bad-lkey', 'denied-write',
             'denied-read', 'cross-pd', 'bounds', 'stale-rkey', 'ud-wrong-qkey')
READINESS_MARKER = 'VMCTL_INFINIBAND_GUEST_COMMAND_STARTED'


class CommandFailure(RuntimeError):
    def __init__(self, message, output, timed_out=False):
        super().__init__(message)
        self.output = output
        self.timed_out = timed_out


def interruption_handler(signum, _frame):
    # selectors retries InterruptedError as an interrupted system call. Use a
    # terminal exception so SIGTERM escapes subprocess.run and reaches cleanup.
    raise RuntimeError(f'Interrupted by signal {signum}')


def connection_unavailable(error):
    # Once the guest has executed the marker, a failed readiness command is a
    # guest failure. Authentication/configuration errors are never boot retries.
    if READINESS_MARKER in error.output.splitlines():
        return False
    output = error.output.lower()
    if any(message in output for message in ('permission denied', 'host key verification failed',
                                             'bad permissions', 'identity file')):
        return False
    if error.timed_out:
        return True  # SSH did not reach the first guest command within this attempt.
    return ('vsock endpoint could not be connected' in output and
            any(message in output for message in ('connection refused', 'connection timed out',
                                                   'connection reset', 'context deadline exceeded')))


def require_host(client_override=None):
    if platform.system() != 'Linux' or platform.machine() not in ('x86_64', 'aarch64', 'arm64'):
        raise RuntimeError('The InfiniBand fixture requires amd64 or arm64 Linux')
    if not os.access('/dev/kvm', os.R_OK | os.W_OK):
        raise RuntimeError('Readable/writable /dev/kvm is required; TCG is not accepted')
    client = shutil.which(str(client_override) if client_override is not None else 'vm')
    if client is None:
        raise RuntimeError('The selected vm client must be executable and available')
    result = subprocess.run(['systemctl', '--user', 'show', 'vm-daemon.service',
                             '-p', 'MainPID', '--value'], check=True,
                            stdout=subprocess.PIPE, text=True, timeout=10)
    pid = int(result.stdout.strip())
    if pid <= 0:
        raise RuntimeError('The managed vm user daemon is not running')
    executable = Path(f'/proc/{pid}/exe')
    if not executable.samefile(client):
        raise RuntimeError(f'Selected vm does not match the running daemon: {client}')
    result = subprocess.run(['systemctl', '--user', 'show', 'vm-daemon.service',
                             '-p', 'Environment', '--value'], check=True,
                            stdout=subprocess.PIPE, text=True, timeout=10)
    settings = dict(item.split('=', 1) for item in shlex.split(result.stdout) if '=' in item)
    daemon_state = settings.get('VM_STATE_DIR')
    if daemon_state and Path(os.environ.get('VM_STATE_DIR', '')).resolve() != Path(daemon_state).resolve():
        raise RuntimeError(f'Export VM_STATE_DIR={daemon_state} to match the running daemon')
    return str(Path(client).resolve())


def check_pingpong(output, size, iterations):
    if not re.search(rf'\b{iterations} iters in\b', output):
        raise RuntimeError('RC ping-pong did not report the expected iteration count')
    if not re.search(rf'\b{size * iterations * 2} bytes in\b', output):
        raise RuntimeError('RC ping-pong did not report the expected transferred byte count')


def subnet_up_count(output):
    # OpenSM 3.3.23 osm_state_mgr.c logs this after activation and pending
    # transactions. ACTIVE ports alone can precede a successful sweep.
    return len(re.findall(r'(?:^| -> )SUBNET UP(?: \(sweep disabled\))?$', output, re.MULTILINE))


def parse_pma(output):
    counters = {}
    for field in ('PortXmitPkts', 'PortRcvPkts', 'PortXmitData', 'PortRcvData'):
        values = re.findall(rf'^{field}:[. \t]*([0-9]+)[ \t]*$', output, re.MULTILINE)
        if len(values) != 1 or int(values[0]) > 0xffffffffffffffff:
            raise RuntimeError(f'perfquery did not return one valid {field} counter')
        counters[field] = int(values[0])
    return counters


def check_counter_increase(before, after):
    for field in ('PortXmitPkts', 'PortRcvPkts', 'PortXmitData', 'PortRcvData'):
        if after[field] <= before[field]:
            raise RuntimeError(f'PMA {field} did not increase across verified IB traffic: '
                               f'{before[field]} -> {after[field]}')


def check_conformance(output, scenario, role):
    expected = 0
    if role == 'client' and scenario == 'bad-lkey':
        expected = 4  # IBV_WC_LOC_PROT_ERR in the stable verbs ABI.
    elif role == 'client' and scenario not in ('write', 'read', 'ud', 'ud-wrong-qkey'):
        expected = 10  # IBV_WC_REM_ACCESS_ERR.
    try:
        result = json.loads(output)
    except (ValueError, TypeError) as error:
        raise RuntimeError('Conformance probe did not produce one complete JSON result') from error
    wanted = {'scenario': scenario, 'role': role, 'status': 'passed',
              'bytes': 32 if scenario == 'bounds' else 1024, 'completion_status': expected}
    if scenario == 'stale-rkey':
        if not isinstance(result, dict):
            raise RuntimeError('Revoked-key probe omitted its key and recovery evidence')
        for field in ('revoked_rkey', 'replacement_rkey'):
            key = result.get(field)
            if type(key) is not int or not 0 <= key <= 0xffffffff:
                raise RuntimeError(f'Revoked-key probe returned an invalid {field}')
            wanted[field] = key
        # Linux may reuse a cached MR's exact key after revocation. The failed
        # access must precede re-registration; the fresh valid write must pass.
        wanted.update(replacement_bytes=1024, replacement_completion_status=0)
    if result != wanted:
        raise RuntimeError(f'Conformance probe returned an unexpected result: {result!r}')
    return result


def check_probe_image(manifest, binary, expected_source):
    hashes = {}
    for line in manifest.splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  (.+)', line)
        if not match:
            raise RuntimeError('The guest conformance hash manifest is malformed')
        hashes[match.group(2)] = match.group(1)
    if hashes.get('/tmp/ib-conformance.c') != expected_source:
        raise RuntimeError('The guest image contains an older or different conformance probe; rebuild it')
    match = re.fullmatch(r'([0-9a-f]{64})  /usr/local/bin/ib-conformance\n?', binary)
    if not match or hashes.get('/usr/local/bin/ib-conformance') != match.group(1):
        raise RuntimeError('The guest conformance binary does not match its image manifest')
    return {'source_sha256': expected_source, 'binary_sha256': match.group(1)}


def source_snapshot(root, fixture):
    files = []
    for directory, ignored in ((root / 'devices/mlx5', {'.git', 'build', '__pycache__'}),
                               (fixture, {'.git', 'output', '__pycache__'})):
        if not directory.is_dir():
            raise RuntimeError(f'Cannot record acceptance source: {directory} is missing')
        for current, directories, names in os.walk(directory, followlinks=False):
            directories[:] = sorted(name for name in directories if name not in ignored)
            for name in sorted(names):
                path = Path(current) / name
                if path.is_symlink():
                    files.append({'path': str(path.relative_to(root)), 'symlink': os.readlink(path)})
                elif path.is_file():
                    data = path.read_bytes()
                    files.append({'path': str(path.relative_to(root)), 'bytes': len(data),
                                  'sha256': hashlib.sha256(data).hexdigest()})
    files.sort(key=lambda item: item['path'])
    encoded = json.dumps(files, sort_keys=True, separators=(',', ':')).encode()
    return {'kind': 'working-source-snapshot', 'files': files,
            'sha256': hashlib.sha256(encoded).hexdigest()}


class Run:
    def __init__(self, output, vm):
        self.output = output
        self.vm = vm
        self.sequence = 0
        self.architecture = 'arm64' if platform.machine() in ('aarch64', 'arm64') else 'amd64'
        self.stack_file = FIXTURE / ('vm-arm64.yaml' if self.architecture == 'arm64' else 'vm.yaml')
        self.report = {'started': datetime.now(timezone.utc).isoformat(),
                       'status': 'running', 'checks': [], 'commands': [],
                       'architecture': self.architecture,
                       'coverage': 'stock discovery, OpenSM, RC messaging, RDMA and UD integrity, '
                                   'selected access failures, and endpoint restart; '
                                   'not the full IB-01 through IB-08 gates'}

    def command(self, name, args, timeout=60):
        self.sequence += 1
        log = self.output / f'{self.sequence:03d}-{name}.log'
        record = {'name': name, 'argv': [str(a) for a in args],
                  'timeout_seconds': timeout, 'log': log.name}
        self.report['commands'].append(record)
        try:
            result = subprocess.run(args, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=False, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            captured = error.stdout or b''
            log.write_bytes(captured)
            output = captured.decode('utf-8', errors='replace')
            record['status'] = 'timed_out'
            raise CommandFailure(f'{name} exceeded {timeout}s; see {log}', output, timed_out=True) from error
        # Serial diagnostics may contain arbitrary bytes or an interrupted
        # multibyte character. Keep their exact evidence before decoding the
        # inspection view; command failures and protocol checks remain strict.
        log.write_bytes(result.stdout)
        output = result.stdout.decode('utf-8', errors='replace')
        record['exit_code'] = result.returncode
        if result.returncode != 0:
            raise CommandFailure(f'{name} exited {result.returncode}; see {log}', output)
        return output

    def vm_command(self, name, *args, timeout=60):
        return self.command(name, [self.vm, *args], timeout)

    def shell(self, machine, name, *args, timeout=60):
        return self.vm_command(name, 'shell', machine, '--', *args, timeout=timeout)

    def discover(self, machine, timeout=15):
        return json.loads(self.shell(machine, machine + '-discover',
                                     'sudo', 'python3', '/tmp/infiniband-guest.py', 'discover',
                                     timeout=timeout))

    def wait_guest_ready(self, machine):
        # `vm start` has no wait-ready option on the supported installed client;
        # `vm health` requires a separate health probe. Wait for guest command
        # execution over SSH, bounded across connection attempts.
        started = time.monotonic()
        deadline, attempts = started + 300, 0
        last_error = None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f'{machine} guest SSH readiness exceeded 300s; '
                                   f'last connection failure: {last_error}') from last_error
            attempts += 1
            name = f'{machine}-ready-attempt-{attempts:03d}'
            try:
                output = self.shell(machine, name, 'timeout', '5', 'sh', '-ceu',
                                    f'printf "{READINESS_MARKER}\\n"; true',
                                    timeout=min(20, remaining))
            except CommandFailure as error:
                if not connection_unavailable(error):
                    raise
                last_error = error
                self.report['commands'][-1]['readiness_retry'] = 'guest_connection_unavailable'
            else:
                if READINESS_MARKER not in output.splitlines():
                    raise RuntimeError(f'{machine} readiness returned no guest execution marker')
                return {'status': 'passed', 'attempts': attempts,
                        'elapsed_seconds': time.monotonic() - started}
            time.sleep(min(2, max(0, deadline - time.monotonic())))

    def wait_subnet(self, phase, minimum_messages=1):
        deadline = time.monotonic() + 90
        while True:
            active = {}
            for machine in MACHINES:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError(f'{phase}: subnet activation exceeded 90s')
                active[machine] = self.discover(machine, timeout=min(15, remaining))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f'{phase}: subnet activation exceeded 90s')
            sm_log = self.shell(MACHINES[0], phase + '-opensm-subnet-up', 'sudo', 'cat',
                                '/tmp/infiniband-opensm.log', timeout=min(15, remaining))
            ports_active = all(d['state'].split(':')[0] == '4' and 0 < d['lid'] < 0xc000
                               for d in active.values())
            if ports_active and subnet_up_count(sm_log) >= minimum_messages:
                if active[MACHINES[0]]['lid'] == active[MACHINES[1]]['lid']:
                    raise RuntimeError('OpenSM assigned the same LID to both HCAs')
                return active
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f'{phase}: both ACTIVE ports and OpenSM SUBNET UP required within 90s')
            time.sleep(min(1, remaining))

    def pingpong(self, server, client, devices, size, events, phase=''):
        label = phase + f'rc-{server[-1]}-to-{client[-1]}-{size}-' + ('events' if events else 'poll')
        iterations = 1000
        common = ['-i', '1', '-p', '18515', '-r', '16', '-m', '1024',
                  '-c', '-s', str(size), '-n', str(iterations)]
        if events:
            common.append('-e')
        self.pair(label, server, client, 18515,
                  ['ibv_rc_pingpong', '-d', devices[server]['device'], *common],
                  ['ibv_rc_pingpong', '-d', devices[client]['device'], *common],
                  lambda output, role: check_pingpong(output, size, iterations))

    def conformance(self, server, client, devices, scenario, phase=''):
        label = phase + f'verbs-{server[-1]}-to-{client[-1]}-{scenario}'
        self.pair(label, server, client, 18516,
                  ['ib-conformance', 'server', devices[server]['device'], scenario, '18516'],
                  ['ib-conformance', 'client', devices[client]['device'], scenario, '18516'],
                  lambda output, role: check_conformance(output, scenario, role))
        self.report['checks'].append({'name': label, 'status': 'passed'})

    def pma(self, machine, devices, phase):
        result = {}
        for kind, options in (('standard', []), ('extended', ['-x'])):
            output = self.shell(machine, phase + '-' + machine + '-pma-' + kind,
                                'sudo', 'timeout', '15', 'perfquery',
                                '-C', devices[machine]['device'], '-P', '1', *options, timeout=20)
            result[kind] = parse_pma(output)
        return result

    def pma_remote(self, machine, peer, devices):
        lid = devices[peer]['lid']
        if not 0 < lid < 0xc000 or lid == devices[machine]['lid']:
            raise RuntimeError('Remote PMA query requires a distinct usable peer LID')
        output = self.shell(machine, machine + '-to-' + peer + '-pma-remote',
                            'sudo', 'timeout', '15', 'perfquery', '-C', devices[machine]['device'],
                            '-P', '1', '-x', str(lid), '1', timeout=20)
        counters = parse_pma(output)
        if any(value == 0 for value in counters.values()):
            raise RuntimeError(f'Remote PMA counters for {peer} are zero after verified traffic')
        return {'peer': peer, 'peer_lid': lid, 'counters': counters}

    def wait_listener(self, label, machine, port, server_process, server_log):
        # One SSH/VSOCK session polls locally. The host deadline includes SSH
        # setup; a slow connection must not consume a separate five-second cap.
        script = ('while :; do '
                  'listeners=$(ss -H -ltn "sport = :$1") || exit "$?"; '
                  'if [ -n "$listeners" ]; then printf "%s\\n" "$listeners"; exit 0; fi; '
                  'sleep 0.1; done')
        args = [self.vm, 'shell', machine, '--', 'timeout', '15', 'sh', '-c',
                script, 'infiniband-listen', str(port)]
        self.sequence += 1
        log = self.output / f'{self.sequence:03d}-{label}-listen.log'
        record = {'name': label + '-listen', 'argv': args, 'timeout_seconds': 20,
                  'guest_timeout_seconds': 15, 'log': log.name, 'status': 'running'}
        self.report['commands'].append(record)
        deadline = time.monotonic() + 20
        with log.open('w') as stream:
            listener = subprocess.Popen(args, stdout=stream, stderr=subprocess.STDOUT)
            try:
                while True:
                    if server_process.poll() is not None:
                        raise RuntimeError(f'{label} server exited before listening; see {server_log}')
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        record['status'] = 'timed_out'
                        raise RuntimeError(f'{label} listener readiness exceeded 20s including SSH; see {log}')
                    if listener.poll() is not None:
                        if listener.returncode != 0:
                            raise RuntimeError(f'{label} listener check exited {listener.returncode}; see {log}')
                        if not re.search(r'^\s*LISTEN[ \t]', log.read_text(), re.MULTILINE):
                            raise RuntimeError(f'{label} listener check produced no listening socket; see {log}')
                        record['status'] = 'passed'
                        return
                    time.sleep(min(0.1, remaining))
            finally:
                if listener.poll() is None:
                    listener.terminate()
                    try:
                        listener.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        listener.kill()
                        listener.wait()
                record['exit_code'] = listener.returncode
                if record['status'] == 'running':
                    record['status'] = 'failed'

    def pair(self, label, server, client, port, server_args, client_args, check):
        server_cmd = [self.vm, 'shell', server, '--', 'sudo', 'timeout', '45', *server_args]
        server_log = self.output / (label + '-server.log')
        record = {'name': label + '-server', 'argv': server_cmd,
                  'timeout_seconds': 45, 'log': server_log.name}
        self.report['commands'].append(record)
        with server_log.open('w') as stream:
            process = subprocess.Popen(server_cmd, stdout=stream, stderr=subprocess.STDOUT)
            try:
                self.wait_listener(label, server, port, process, server_log)
                address = '198.18.49.1' if server.endswith('-a') else '198.18.49.2'
                result = self.shell(client, label + '-client', 'sudo', 'timeout', '30',
                                    *client_args, address, timeout=35)
                check(result, 'client')
                process.wait(timeout=15)
                if process.returncode != 0:
                    raise RuntimeError(f'{label} server exited {process.returncode}; see {server_log}')
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                record['exit_code'] = process.returncode
        check(server_log.read_text(), 'server')

    def inventory(self, name):
        return json.loads(self.vm_command(name, 'ps', '--format', 'json'))

    def record_sources(self):
        root = FIXTURE.parents[1]
        snapshot = source_snapshot(root, FIXTURE)
        (self.output / 'source-snapshot.json').write_text(json.dumps(snapshot, indent=2) + '\n')
        self.report['source_snapshot_sha256'] = snapshot['sha256']
        composition = root / '.vmctl-source-workspace.json'
        if composition.is_file():
            # Composition records starting revisions. A staged working tree may
            # have changed since composition; the fresh snapshot above wins.
            shutil.copyfile(composition, self.output / 'workspace-composition.json')

    def native_logs(self, phase=''):
        # The supported inventory supplies the exact current runtime path. Open
        # only regular files owned by this user; never follow a diagnostic symlink.
        inventory = self.inventory(phase + 'inventory-diagnostics')
        for machine in inventory['machines']:
            if machine['name'] not in MACHINES:
                continue
            runtime = machine.get('runtime') or {}
            path = runtime.get('log_path')
            if not path:
                continue
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                    raise RuntimeError(f'Refusing nonregular or foreign-owned runtime log: {path}')
                limit = 16 * 1024 * 1024
                start = max(0, info.st_size - limit)
                stream.seek(start)
                data = stream.read(limit)
            name = phase + machine['name'] + '-native.log'
            (self.output / name).write_bytes(data)
            self.report.setdefault('native_logs', []).append({
                'machine': machine['name'], 'phase': phase, 'source': path, 'log': name,
                'offset': start, 'bytes': len(data), 'truncated': start > 0,
                'sha256': hashlib.sha256(data).hexdigest()})

    def restart_endpoint(self, before):
        # Called only after this run owns both fixture machines and has passed
        # the data checks. Preserve the old runtime before stopping endpoint B.
        survivor, restarted = MACHINES
        self.native_logs('before-restart-')
        self.shell(restarted, 'before-restart-b-kernel', 'sudo', 'dmesg', timeout=15)
        self.vm_command('before-restart-b-serial', 'logs', restarted, timeout=15)
        sm_log = self.shell(survivor, 'before-restart-opensm', 'sudo', 'cat',
                            '/tmp/infiniband-opensm.log', timeout=15)
        minimum_messages = subnet_up_count(sm_log) + 1
        recovery = {'before': before, 'status': 'running'}
        self.report['endpoint_restart'] = recovery
        try:
            self.vm_command('stop-endpoint-b', 'stop', restarted, timeout=90)
            deadline = time.monotonic() + 30
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError('Endpoint A did not observe peer link-down within 30s')
                down = self.discover(survivor, timeout=min(15, remaining))
                if down['state'].split(':')[0] != '4' and down['physical_state'].split(':')[0] != '5':
                    recovery['survivor_link_down'] = down
                    break
                time.sleep(min(1, max(0, deadline - time.monotonic())))
            self.vm_command('start-endpoint-b', 'start', '--accelerator', 'kvm', restarted, timeout=120)
            recovery['guest_readiness'] = self.wait_guest_ready(restarted)
            self.vm_command('restart-b-copy', 'cp', str(FIXTURE / 'guest.py'),
                            restarted + ':/tmp/infiniband-guest.py')
            setup = json.loads(self.shell(restarted, 'restart-b-setup', 'sudo', 'python3',
                                          '/tmp/infiniband-guest.py', 'setup', 'b'))
            for field in ('node_guid', 'port_guid'):
                if setup[field] != before[restarted][field]:
                    raise RuntimeError(f'Endpoint B changed {field} across VM restart')
            self.shell(survivor, 'restart-opensm-running', 'systemctl', 'is-active',
                       'vmctl-infiniband-sm.service', timeout=15)
            active = self.wait_subnet('restart', minimum_messages)
            for machine in MACHINES:
                for field in ('node_guid', 'port_guid'):
                    if active[machine][field] != before[machine][field]:
                        raise RuntimeError(f'{machine} changed {field} across peer restart')
            recovery['after'] = active
            for server, client in (MACHINES, tuple(reversed(MACHINES))):
                for events in (False, True):
                    self.pingpong(server, client, active, 4097, events, phase='restart-')
                for scenario in ('write', 'read', 'ud'):
                    self.conformance(server, client, active, scenario, phase='restart-')
            recovery['status'] = 'passed'
            self.report['checks'].append({'name': 'endpoint-restart', 'status': 'passed'})
        except (Exception, KeyboardInterrupt) as error:
            recovery['status'], recovery['error'] = 'failed', str(error)
            raise
        finally:
            try:
                self.native_logs('after-restart-')
            except Exception as error:
                self.report.setdefault('collection_errors', []).append(str(error))

    def execute(self):
        owned = False
        cleanup_errors = []
        try:
            self.vm_command('version', 'version', '--format', 'json')
            self.vm_command('doctor', 'doctor', timeout=120)
            inventory = self.inventory('inventory-before')
            names = {machine['name'] for machine in inventory['machines']}
            if names.intersection(MACHINES):
                raise RuntimeError('Fixture VM names already exist; refusing to take ownership')
            stacks = self.vm_command('stacks-before', 'stack', 'list')
            if any(line.split()[:1] == [STACK] for line in stacks.splitlines()):
                raise RuntimeError('The infiniband stack already exists; refusing to replace it')
            self.vm_command('validate', 'stack', 'validate', '-f', str(self.stack_file))
            self.vm_command('image-layers', 'image', 'layers',
                            f'infiniband/guest-{self.architecture}:latest')
            self.record_sources()
            # From here cleanup also owns partially completed startup.
            owned = True
            self.vm_command('up', 'stack', 'up', '-f', str(self.stack_file), timeout=900)
            devices = {}
            for machine in MACHINES:
                self.vm_command(machine + '-copy', 'cp', str(FIXTURE / 'guest.py'),
                                machine + ':/tmp/infiniband-guest.py')
                devices[machine] = json.loads(self.shell(
                    machine, machine + '-setup', 'sudo', 'python3',
                    '/tmp/infiniband-guest.py', 'setup', machine[-1]))
                if devices[machine]['state'].split(':')[0] == '4':
                    raise RuntimeError(f'{machine} is ACTIVE before any SM was started')
                self.shell(machine, machine + '-versions', 'sh', '-ceu',
                           'uname -a; cat /usr/local/share/infiniband-fixture/packages.tsv; '
                           'modinfo mlx5_core; modinfo mlx5_ib; lspci -nnk')
                manifest = self.shell(machine, machine + '-probe-manifest', 'cat',
                                      '/usr/local/share/infiniband-fixture/conformance.sha256')
                binary = self.shell(machine, machine + '-probe-binary', 'sha256sum',
                                    '/usr/local/bin/ib-conformance')
                expected = hashlib.sha256((FIXTURE / 'guest/conformance.c').read_bytes()).hexdigest()
                self.report.setdefault('probe_images', {})[machine] = check_probe_image(
                    manifest, binary, expected)
                self.shell(machine, machine + '-verbs', 'ibv_devinfo', '-v',
                           '-d', devices[machine]['device'])
            if devices[MACHINES[0]]['port_guid'] == devices[MACHINES[1]]['port_guid']:
                raise RuntimeError('The two HCAs report the same port GUID')
            self.report['before_sm'] = devices
            self.report['checks'].append({'name': 'discovery-smoke', 'status': 'passed'})
            self.shell(MACHINES[0], 'start-opensm', 'sudo', 'systemd-run',
                       '--unit=vmctl-infiniband-sm', '--property=RuntimeMaxSec=1800',
                       '/usr/sbin/opensm', '--guid', devices[MACHINES[0]]['port_guid'],
                       '--log_file', '/tmp/infiniband-opensm.log', '--console', 'off')
            active = self.wait_subnet('initial')
            self.report['after_sm'] = active
            self.report['checks'].append({'name': 'subnet-smoke', 'status': 'passed'})
            pma = self.report['pma'] = {}
            for machine in MACHINES:
                try:
                    pma[machine] = {'status': 'pending_after_traffic',
                                    'before': self.pma(machine, active, 'before-traffic')}
                except Exception as error:
                    pma[machine] = {'status': 'failed', 'error': str(error)}
            for server, client in (MACHINES, tuple(reversed(MACHINES))):
                for events in (False, True):
                    for size in (1, 1024, 4096, 4097):
                        self.pingpong(server, client, devices, size, events)
            self.report['checks'].append({'name': 'rc-integrity-smoke', 'status': 'passed'})
            for server, client in (MACHINES, tuple(reversed(MACHINES))):
                for scenario in SCENARIOS:
                    self.conformance(server, client, devices, scenario)
            for machine in MACHINES:
                record = pma[machine]
                if record['status'] != 'failed':
                    try:
                        record['after'] = self.pma(machine, active, 'after-traffic')
                        check_counter_increase(record['before']['extended'], record['after']['extended'])
                        record['status'] = 'passed'
                    except Exception as error:
                        record.update(status='failed', error=str(error))
                self.report['checks'].append({'name': machine + '-pma-counters', 'status': record['status']})
            remote_pma = self.report['remote_pma'] = {}
            for machine, peer in (MACHINES, tuple(reversed(MACHINES))):
                try:
                    remote_pma[machine] = dict(self.pma_remote(machine, peer, active), status='passed')
                except Exception as error:
                    remote_pma[machine] = {'peer': peer, 'peer_lid': active[peer]['lid'],
                                           'status': 'failed', 'error': str(error)}
                self.report['checks'].append({'name': machine + '-to-' + peer + '-pma-remote',
                                              'status': remote_pma[machine]['status']})
            self.restart_endpoint(active)
            if any(record['status'] != 'passed' for record in (*pma.values(), *remote_pma.values())):
                raise RuntimeError('PMA counter smoke failed; see the per-port pma results')
            self.report['status'] = 'passed'
        except (Exception, KeyboardInterrupt) as error:
            self.report['status'] = 'failed'
            self.report['error'] = str(error)
        finally:
            if owned:
                try:
                    self.native_logs()
                except Exception as error:
                    self.report.setdefault('collection_errors', []).append(str(error))
                for machine in MACHINES:
                    try:
                        self.shell(machine, machine + '-kernel-log', 'sudo', 'dmesg', timeout=15)
                    except Exception as error:
                        self.report.setdefault('collection_errors', []).append(str(error))
                    try:
                        self.vm_command(machine + '-serial-log', 'logs', machine, timeout=15)
                    except Exception as error:
                        self.report.setdefault('collection_errors', []).append(str(error))
                try:
                    self.shell(MACHINES[0], 'opensm-log', 'sudo', 'cat',
                               '/tmp/infiniband-opensm.log', timeout=15)
                except Exception as error:
                    self.report.setdefault('collection_errors', []).append(str(error))
                try:
                    self.vm_command('down', 'stack', 'down', '-f', str(self.stack_file), timeout=180)
                    remaining = self.inventory('inventory-after')
                    if {m['name'] for m in remaining['machines']}.intersection(MACHINES):
                        raise RuntimeError('Fixture VMs remain after stack cleanup')
                    self.vm_command('stacks-after', 'stack', 'list')
                except Exception as error:
                    cleanup_errors.append(str(error))
            if cleanup_errors:
                self.report['cleanup_errors'] = cleanup_errors
                self.report['status'] = 'failed'
            if self.report.get('collection_errors') and self.report['status'] == 'passed':
                self.report['status'] = 'failed'
            self.report['cleanup'] = 'failed' if cleanup_errors else ('passed' if owned else 'not_needed')
            self.report['finished'] = datetime.now(timezone.utc).isoformat()
            (self.output / 'report.json').write_text(json.dumps(self.report, indent=2) + '\n')
        return self.report['status'] == 'passed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--check-host', action='store_true')
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, interruption_handler)
    vm = require_host()
    if args.check_host:
        print('Installed client matches the running daemon; native KVM is available.')
        return 0
    output = args.output or FIXTURE / 'output' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output.mkdir(parents=True, exist_ok=False)
    passed = Run(output, vm).execute()
    print(f'InfiniBand smoke {"passed" if passed else "failed"}: {output / "report.json"}')
    return 0 if passed else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f'InfiniBand fixture cannot run: {error}', file=sys.stderr)
        sys.exit(1)
