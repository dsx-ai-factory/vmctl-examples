#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Bounded guest fault, resource, fabric-isolation and Ethernet coexistence tests."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time

import acceptance
from advanced_results import PAIRED, validate

FIXTURE = Path(__file__).resolve().parent
MAIN = 'infiniband-extended'
FAULT = 'infiniband-fault'
IB = tuple('infiniband-ext-' + endpoint for endpoint in 'abcd')
ETH = ('infiniband-eth-a', 'infiniband-eth-b')
FAULT_VMS = ('infiniband-fault-a', 'infiniband-fault-b')
GROUPS = ('resources', 'isolation', 'lifecycle', 'faults', 'coexistence')
FAULTS = (
    ('drop-recovery', 'drop', 'rc-request', 'b', 1, 'rc-ordered'),
    ('duplicate-delivery', 'duplicate', 'rc-request', 'b', 1, 'rc-ordered'),
    ('malformed-recovery', 'malformed', 'rc-request', 'b', 1, 'rc-ordered'),
    ('response-reordering', 'reorder', 'rc-read-response', 'a', 1, 'read-segmented'),
    ('retry-exhaustion', 'drop', 'rc-request', 'b', 32, 'packet-loss'),
    ('ud-loss', 'drop', 'ud', 'b', 1, 'ud-drop'),
)
ISOLATION_COUNTER_BITS = {'port_rcv_packets': 64, 'port_rcv_data': 64, 'port_rcv_errors': 16}


def topology(root, architecture, *, ethernet=False, fault=None):
    """Use only existing stack fields; faults are native-device parameters."""
    name = FAULT if fault else MAIN
    names = FAULT_VMS if fault else IB
    mgmt = name + '-management'
    document = {'version': '0.6', 'name': name, 'networks': {mgmt: {'mtu': 1500}},
                'devices': {}, 'vms': {}}
    image = f'infiniband/guest-{architecture}:latest'

    def machine():
        value = dict(image=image, arch='x86_64' if architecture == 'amd64' else 'aarch64',
                     accelerator='kvm', cpu_model='host', cpus=2, memory_mib=2048,
                     wait_ready=True, ready_timeout='5m')
        if architecture == 'arm64':
            value['firmware'] = '/usr/share/AAVMF/AAVMF_CODE.fd'
        return value

    for index, vm_name in enumerate(names):
        cable = 'cable-' + str(index // 2)
        if cable not in document['devices']:
            device = {'build': str(root / 'devices/mlx5/cmd/mlx5-ib')}
            if fault:
                _, mode, target, port, count, _ = fault
                device['parameters'] = dict(fault_mode=mode, fault_target=target,
                                            fault_port=port, fault_count=str(count))
            document['devices'][cable] = device
        value = machine()
        value['nics'] = [{'network': mgmt, 'mac': f'02:49:42:00:00:0{index + 1}'}]
        value['devices'] = {'hca': {'source': cable, 'port': 'ab'[index % 2]}}
        document['vms'][vm_name] = value
    if ethernet:
        network = MAIN + '-ethernet'
        document['networks'][network] = {'mtu': 1500}
        for index, vm_name in enumerate(ETH):
            source = 'ethernet-' + str(index)
            document['devices'][source] = {
                'build': str(root / 'devices/mlx5/cmd/mlx5-direct'),
                'parameters': {'mac': f'02:49:50:00:0{index}:00', 'num_vfs': '0',
                               'sriov_enabled': 'false'}}
            value = machine()
            value['nics'] = []
            value['devices'] = {'nic': {'source': source, 'port': 'dpu', 'network': network}}
            document['vms'][vm_name] = value
    return document


def fault_evidence(text, profile):
    _, mode, target, port, _, _ = profile
    records = []
    for line in text.splitlines():
        marker = 'mlx5-ib-fault '
        if marker not in line:
            continue
        record = json.loads(line.split(marker, 1)[1])
        if (record.get('mode'), record.get('target'), record.get('attachment')) != (mode, target, port):
            continue
        if record.get('action') == mode and record.get('applied') is True:
            if mode == 'reorder':
                numbers = (record.get('psn'), record.get('second_psn'))
                if (any(type(value) is not int or not 0 <= value <= 0xffffff for value in numbers)
                        or numbers[0] == numbers[1]):
                    raise RuntimeError('Reorder evidence must identify two distinct valid packet sequence numbers')
            records.append(record)
    if not records:
        raise RuntimeError(f'No applied {mode}/{target}/{port} injection evidence; a configured or timed-out hold is insufficient')
    return records


def validate_isolation_snapshot(snapshot, label):
    if not isinstance(snapshot, dict) or set(snapshot) != set(ISOLATION_COUNTER_BITS):
        raise RuntimeError(f'{label}: missing or unexpected isolation counters: {snapshot!r}')
    for name, bits in ISOLATION_COUNTER_BITS.items():
        value = snapshot[name]
        if type(value) is not int or not 0 <= value < (1 << bits):
            raise RuntimeError(f'{label}: invalid {name} counter: {value!r}')
        # This standard PMA counter saturates, so equality at its maximum
        # cannot prove that no additional rejected packets arrived.
        if name == 'port_rcv_errors' and value == (1 << bits) - 1:
            raise RuntimeError(f'{label}: saturated {name} cannot prove containment')
    return snapshot


def isolation_counter_evidence(before, after, local, foreign):
    deltas = {}
    for receiver in (local, foreign):
        first = validate_isolation_snapshot(before[receiver], receiver + ' before')
        last = validate_isolation_snapshot(after[receiver], receiver + ' after')
        deltas[receiver] = {name: last[name] - first[name] for name in ISOLATION_COUNTER_BITS}
        if any(value < 0 for value in deltas[receiver].values()):
            raise RuntimeError(f'{receiver}: isolation counter decreased or reset')
    if any(deltas[foreign].values()):
        raise RuntimeError(f'Cross-fabric target {foreign} received accepted or rejected packets: {deltas[foreign]}')
    # The local guard remains INIT and has no connected remote QPN. Its
    # session-admission rejections count only as receive errors, before the
    # accepted-packet counter. Buffer/CQ checks alone cannot locate the traffic.
    if deltas[local]['port_rcv_errors'] <= 0:
        raise RuntimeError(f'No local-cable rejection for {local}; isolation needs observed request arrivals')
    return deltas


def lifecycle_ready(client, server, sending, serving):
    """Validate admitted SEND2 held pending by RNR, then check both processes."""
    fields = {'readiness_version', 'pid', 'role', 'completed', 'completed_bytes', 'pending_wr_id',
              'pending_send_qpn', 'local_qpn', 'peer_qpn', 'local_lid', 'peer_lid', 'qp_state',
              'rnr_retry', 'receiver_rq_empty', 'pending_evidence', 'local_counters_before',
              'local_counters_after', 'peer_counters_before', 'peer_counters_after'}
    for role, value in (('client', client), ('server', server)):
        if not isinstance(value, dict) or set(value) != fields:
            raise RuntimeError(f'In-flight {role}: readiness fields do not identify an admitted pending SEND')
        expected = dict(readiness_version=1, role=role, completed=1, completed_bytes=64,
                        pending_wr_id=2, qp_state='RTS', rnr_retry=7, receiver_rq_empty=True,
                        pending_evidence='rnr-counter-roundtrip')
        if any(type(value[key]) is not type(wanted) or value[key] != wanted for key, wanted in expected.items()):
            raise RuntimeError(f'In-flight {role}: wrong pending-SEND readiness evidence')
        for field, maximum in (('pid', 0x7fffffff), ('pending_send_qpn', 0xffffff),
                               ('local_qpn', 0xffffff), ('peer_qpn', 0xffffff),
                               ('local_lid', 0xbfff), ('peer_lid', 0xbfff)):
            if type(value[field]) is not int or not 0 < value[field] <= maximum:
                raise RuntimeError(f'In-flight {role}: invalid readiness {field}')
        for side in ('local', 'peer'):
            before, after = value[side + '_counters_before'], value[side + '_counters_after']
            for snapshot in (before, after):
                if (not isinstance(snapshot, dict) or set(snapshot) != {'rx_packets', 'tx_packets'} or
                        any(type(count) is not int or not 0 <= count <= 0xffffffffffffffff
                            for count in snapshot.values())):
                    raise RuntimeError(f'In-flight {role}: invalid {side} counter evidence')
            if any(after[field] <= before[field] for field in before):
                raise RuntimeError(f'In-flight {role}: no bidirectional {side} counter growth for pending SEND')
    for field in ('qpn', 'lid'):
        if client['local_' + field] != server['peer_' + field] or client['peer_' + field] != server['local_' + field]:
            raise RuntimeError(f'In-flight readiness has inconsistent peer {field} identities')
    if client['pending_send_qpn'] != client['local_qpn'] or server['pending_send_qpn'] != client['local_qpn']:
        raise RuntimeError('In-flight readiness identifies a different pending sender QP')
    for when in ('before', 'after'):
        if (client['local_counters_' + when] != server['peer_counters_' + when] or
                client['peer_counters_' + when] != server['local_counters_' + when]):
            raise RuntimeError('In-flight readiness has inconsistent reciprocal counter snapshots')
    evidence = {'client': client, 'server': server, 'checked_at': datetime.now(timezone.utc).isoformat()}
    for role, process in (('server', serving), ('client', sending)):
        diagnostic = process.log.read_bytes()
        if diagnostic.strip():
            raise RuntimeError(f'In-flight {role} emitted diagnostics before peer shutdown; see {process.log}')
        code = process.process.poll()
        if code is not None:
            raise RuntimeError(f'In-flight {role} exited {code} before peer shutdown; see {process.log}')
        evidence[role + '_alive'] = True
    return evidence


def lifecycle_server_shutdown(output, code):
    # vm shell preserves OpenSSH/remote exit status. The workload never exits
    # successfully by itself. Do not mistake a probe error or timeout for stop.
    if code not in (129, 137, 143, 255):
        raise RuntimeError(f'In-flight receiver exited {code}; expected peer-stop signal or SSH disconnect')
    allowed = (
        r'Connection to vm-[0-9a-f-]+ closed(?: by remote host)?\.',
        r'Connection (?:closed|reset) by UNKNOWN port [0-9]+',
        r'Read from remote host vm-[0-9a-f-]+: Connection reset by peer',
        r'client_loop: send disconnect: Broken pipe',
    )
    raw_lines = [line for line in output.splitlines() if line.strip()]
    lines = list(raw_lines)
    reset = None
    blocks = [index for index, line in enumerate(lines) if line == 'vm: vsock stream failed']
    if blocks:
        index = blocks[0]
        match = (re.fullmatch(r'  system error: read vsock-([1-9][0-9]{0,9})-22: connection reset by peer',
                             lines[index + 2]) if index + 2 < len(lines) else None)
        if (len(blocks) != 1 or code != 255 or index + 2 >= len(lines) or
                lines[index + 1] != '  direction: guest to standard output' or not match or
                not 3 <= int(match.group(1)) < 0xffffffff):
            raise RuntimeError('In-flight receiver emitted an invalid vsock reset diagnostic')
        reset = {'cid': int(match.group(1)), 'port': 22, 'direction': 'guest to standard output',
                 'reason': 'connection reset by peer'}
        del lines[index:index + 3]
        if not lines:
            raise RuntimeError('In-flight receiver vsock reset has no matching SSH disconnect diagnostic')
    if any(not any(re.fullmatch(pattern, line.strip()) for pattern in allowed) for line in lines):
        raise RuntimeError('In-flight receiver emitted a probe error or unrecognized shutdown diagnostic')
    evidence = {'exit_code': code, 'transport_diagnostics': raw_lines}
    if reset is not None:
        evidence['vsock_reset'] = reset
    return evidence


class Background:
    def __init__(self, run, label, args, timeout=120):
        self.log = run.output / (label + '.log')
        self.record = dict(name=label, argv=args, timeout_seconds=timeout, log=self.log.name)
        run.report['commands'].append(self.record)
        self.stream = self.log.open('w')
        try:
            self.process = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                            stdout=self.stream, stderr=subprocess.STDOUT)
        except BaseException:
            self.stream.close()
            raise
        self.deadline = time.monotonic() + timeout
        run.background.append(self)

    def finish(self, expected=0):
        self.process.wait(timeout=max(.1, self.deadline - time.monotonic()))
        self.stream.flush()
        self.record['exit_code'] = self.process.returncode
        if expected is not None and self.process.returncode != expected:
            raise RuntimeError(f'{self.record["name"]} exited {self.process.returncode}; see {self.log}')
        return self.log.read_text()

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.record['exit_code'] = self.process.returncode
        self.stream.close()


class ExtendedRun(acceptance.Run):
    def __init__(self, output, vm, groups):
        super().__init__(output, vm)
        self.groups = groups
        self.with_ethernet = 'coexistence' in groups
        self.background = []
        self.owned = {}
        self.ever_owned = False
        self.devices = {}
        self.addresses = {name: f'198.18.49.{index + 1}' for index, name in enumerate(IB)}
        self.addresses.update({name: f'198.18.49.{index + 1}' for index, name in enumerate(FAULT_VMS)})
        self.ethernet = None
        self.report.update(coverage='bounded fault injection, resource failures, two-fabric containment, '
                           'in-flight peer shutdown and Ethernet integrity; selected IB-03 through IB-08 cases',
                           selected_groups=list(groups), not_run_groups=sorted(set(GROUPS) - set(groups)))

    def passed(self, name, **evidence):
        self.report['checks'].append(dict(name=name, status='passed', **evidence))
        self.save()

    def save(self):
        (self.output / 'report.json').write_text(json.dumps(self.report, indent=2) + '\n')

    def pair(self, label, server, client, port, server_args, client_args, check):
        server_command = [self.vm, 'shell', server, '--', 'sudo', 'timeout', '100', *server_args]
        process = Background(self, label + '-server', server_command, 115)
        try:
            self.wait_listener(label, server, port, process.process, process.log)
            client_result = self.shell(client, label + '-client', 'sudo', 'timeout', '85',
                                       *client_args, self.addresses[server], timeout=90)
            checked_client = check(client_result, 'client')
            checked_server = check(process.finish(), 'server')
            return {'client': checked_client, 'server': checked_server}
        finally:
            process.close()

    def advanced(self, server, client, scenario, label):
        result = self.pair(label, server, client, 18516,
                           ['ib-conformance', 'server', self.devices[server]['device'], scenario, '18516'],
                           ['ib-conformance', 'client', self.devices[client]['device'], scenario, '18516'],
                           lambda output, role: validate(output, scenario, role))
        self.passed(label, results=result)
        return result

    def start_stack(self, name, document):
        manifests = self.report.setdefault('stack_manifests', [])
        path = self.output / f'{name}-{len(manifests) + 1:03d}.yaml'
        data = (json.dumps(document, indent=2) + '\n').encode()
        with path.open('xb') as stream:
            stream.write(data)
        manifests.append(dict(stack=name, file=path.name, sha256=hashlib.sha256(data).hexdigest()))
        self.vm_command(name + '-validate', 'stack', 'validate', '-f', str(path))
        self.owned[name] = (path, tuple(document['vms']))
        self.ever_owned = True
        self.vm_command(name + '-up', 'stack', 'up', '-f', str(path), timeout=900)

    def down(self, name):
        path, names = self.owned[name]
        self.vm_command(name + '-down', 'stack', 'down', '-f', str(path), timeout=240)
        remaining = {m['name'] for m in self.inventory(name + '-after')['machines']}
        if remaining.intersection(names):
            raise RuntimeError(f'{name}: owned VMs remain after cleanup: {remaining.intersection(names)}')
        stacks = self.vm_command(name + '-stacks-after', 'stack', 'list')
        if any(line.split()[:1] == [name] for line in stacks.splitlines()):
            raise RuntimeError(f'{name}: stack remains after cleanup')
        del self.owned[name]

    def setup_hcas(self, names):
        for index, name in enumerate(names):
            self.vm_command(name + '-copy', 'cp', str(FIXTURE / 'guest.py'), name + ':/tmp/infiniband-guest.py')
            data = json.loads(self.shell(name, name + '-setup', 'sudo', 'python3',
                                         '/tmp/infiniband-guest.py', 'setup', 'abcd'[index]))
            if data['state'].split(':')[0] == '4':
                raise RuntimeError(f'{name} was ACTIVE before its subnet manager started')
            self.devices[name] = data
            self.shell(name, name + '-versions', 'sh', '-ceu',
                       'uname -a; cat /usr/local/share/infiniband-fixture/packages.tsv; ibv_devinfo -v; lspci -nnk')
            manifest = self.shell(name, name + '-probe-manifest', 'cat',
                                  '/usr/local/share/infiniband-fixture/conformance.sha256')
            binary = self.shell(name, name + '-probe-binary', 'sha256sum', '/usr/local/bin/ib-conformance')
            expected = hashlib.sha256((FIXTURE / 'guest/conformance.c').read_bytes()).hexdigest()
            self.report.setdefault('probe_images', {})[name] = acceptance.check_probe_image(manifest, binary, expected)
        for start in range(0, len(names), 2):
            pair = names[start:start + 2]
            self.start_sm(pair[0])
            self.wait_pair(pair, 'initial-' + pair[0])

    def start_sm(self, name):
        self.shell(name, name + '-start-sm', 'sudo', 'systemd-run', '--unit=vmctl-infiniband-sm',
                   '--property=RuntimeMaxSec=3600', '/usr/sbin/opensm',
                   '--guid', self.devices[name]['port_guid'], '--log_file',
                   '/tmp/infiniband-opensm.log', '--console', 'off')

    def wait_pair(self, names, label, minimum_messages=1):
        deadline = time.monotonic() + 90
        def remaining():
            value = deadline - time.monotonic()
            if value <= 0:
                raise RuntimeError(f'{label}: both ports and OpenSM did not recover within 90 seconds')
            return value
        while True:
            found = {name: self.discover(name, timeout=min(15, remaining())) for name in names}
            log = self.shell(names[0], label + '-sm', 'sudo', 'cat', '/tmp/infiniband-opensm.log',
                             timeout=min(15, remaining()))
            remaining()
            if (all(info['state'].startswith('4:') and 0 < info['lid'] < 0xc000 for info in found.values())
                    and len({info['lid'] for info in found.values()}) == 2
                    and acceptance.subnet_up_count(log) >= minimum_messages):
                self.devices.update(found)
                return found
            time.sleep(min(1, remaining()))

    def positive_pair(self, names, label):
        for server, client in (names, tuple(reversed(names))):
            self.pingpong(server, client, self.devices, 4097, True, phase=label + '-')
            for scenario in ('write', 'read', 'ud'):
                self.conformance(server, client, self.devices, scenario, phase=label + '-')
        self.passed(label + '-integrity')

    def collect_native(self, prefix, names):
        logs = {}
        for machine in self.inventory(prefix + '-inventory')['machines']:
            if machine['name'] not in names:
                continue
            path = (machine.get('runtime') or {}).get('log_path')
            if not path:
                continue
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                    raise RuntimeError(f'Unsafe native runtime log: {path}')
                start = max(0, info.st_size - 16 * 1024 * 1024)
                stream.seek(start)
                data = stream.read(16 * 1024 * 1024)
            captures = self.report.setdefault('native_logs', [])
            name = f'{len(captures) + 1:03d}-' + prefix + '-' + machine['name'] + '-native.log'
            with (self.output / name).open('xb') as snapshot:
                snapshot.write(data)
            logs[machine['name']] = data.decode(errors='replace')
            captures.append(dict(machine=machine['name'], log=name,
                source=path, offset=start, truncated=start > 0, sha256=hashlib.sha256(data).hexdigest()))
        return logs

    def checkpoint(self, label):
        self.positive_pair(IB[2:], label + '-independent-fabric')
        if self.ethernet:
            self.ethernet.checkpoint(label)

    def resources(self):
        for scenario in PAIRED:
            for server, client in (IB[:2], tuple(reversed(IB[:2]))):
                self.advanced(server, client, scenario, f'resources-{server[-1]}-{client[-1]}-{scenario}')
                if scenario == 'peer-qp-reset':
                    self.positive_pair((server, client), f'resources-{server[-1]}-{client[-1]}-reset-fresh-recovery')
            self.checkpoint('after-' + scenario)
        self.positive_pair(IB[:2], 'resources-fresh-recovery')

    def wait_file(self, name, path, label, process, timeout=20):
        # The producer exclusively creates the file before writing its small
        # JSON record. Never treat that short publication window as readiness.
        script = ('import json, pathlib, sys, time\n'
                  'while True:\n'
                  ' try: value=json.loads(pathlib.Path(sys.argv[1]).read_text())\n'
                  ' except (FileNotFoundError, json.JSONDecodeError): time.sleep(0.05)\n'
                  ' else: print(json.dumps(value)); break\n')
        output = self.shell(name, label, 'sudo', 'timeout', str(timeout), 'python3', '-c', script,
                            path, timeout=timeout + 5)
        if process.process.poll() is not None:
            raise RuntimeError(f'{label}: probe exited before the action; see {process.log}')
        return json.loads(output)

    def isolation_snapshot(self, name, label, timeout=5):
        # sysfs invokes the driver's process_mad/MAD_IFC directly. perfquery
        # instead posts QP1 requests, including local loopback packets, which
        # would perturb the counters used to prove cable containment.
        script = ('import json, pathlib, sys\n'
                  'base=pathlib.Path("/sys/class/infiniband")/sys.argv[1]/"ports/1/counters"\n'
                  'print(json.dumps({name: int((base/name).read_text()) for name in sys.argv[2:]}))\n')
        output = self.shell(name, label + '-' + name, 'sudo', 'timeout', str(timeout),
                            'python3', '-c', script, self.devices[name]['device'],
                            *ISOLATION_COUNTER_BITS, timeout=timeout + 1)
        return validate_isolation_snapshot(json.loads(output), label + '-' + name)

    def quiet_isolation_counters(self, names, label, timeout=6):
        # Retain every sample so the evidence proves observation is quiet.
        # This also drains already queued SM work after pausing the masters.
        deadline = time.monotonic() + timeout
        samples = []
        while time.monotonic() < deadline:
            snapshot = {}
            for name in names:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError(f'{label}: isolation counters did not become quiescent')
                snapshot[name] = self.isolation_snapshot(name, f'{label}-{len(samples) + 1}',
                                                         timeout=min(3, remaining))
            samples.append(snapshot)
            if len(samples) > 1:
                for name in names:
                    if any(snapshot[name][field] < samples[-2][name][field]
                           for field in ISOLATION_COUNTER_BITS):
                        raise RuntimeError(f'{label}: {name} isolation counter decreased or reset')
                if samples[-1] == samples[-2]:
                    return samples
            time.sleep(min(.1, max(0, deadline - time.monotonic())))
        raise RuntimeError(f'{label}: isolation counters did not become quiescent')

    def isolation(self):
        # Both fabrics reuse the same LIDs and guest-allocated QPNs. Hold both
        # INIT receive buffers while cross-fabric metadata is exchanged over TCP.
        guards = {}
        ready_path, release_path = '/tmp/ib-guard-ready.json', '/tmp/ib-guard-release'
        for server in (IB[1], IB[3]):
            args = [self.vm, 'shell', server, '--', 'sudo', 'timeout', '140', 'env',
                    'IB_CONFORMANCE_GUARD_READY_FILE=' + ready_path,
                    'IB_CONFORMANCE_GUARD_RELEASE_FILE=' + release_path,
                    'ib-conformance', 'server', self.devices[server]['device'], 'fabric-isolation', '18516']
            guard = Background(self, 'isolation-' + server + '-guard', args, 150)
            guards[server] = guard
            self.wait_listener('isolation-' + server, server, 18516, guard.process, guard.log)
        ready = {name: self.wait_file(name, ready_path, 'guard-ready-' + name, proc) for name, proc in guards.items()}
        if len({entry['local_lid'] for entry in ready.values()}) != 1 or len({entry['local_qpn'] for entry in ready.values()}) != 1:
            raise RuntimeError(f'Isolation must deliberately reuse receiver LIDs and QPNs: {ready}')
        results = []
        try:
            # Pausing OpenSM leaves the configured ports ACTIVE. Read counters
            # through sysfs so observation does not send management packets.
            for master in (IB[0], IB[2]):
                self.shell(master, master + '-pause-sm', 'sudo', 'systemctl', 'kill',
                           '--kill-whom=main', '--signal=STOP', 'vmctl-infiniband-sm')
            for client, foreign, local in ((IB[0], IB[3], IB[1]), (IB[2], IB[1], IB[3])):
                before_samples = self.quiet_isolation_counters((local, foreign), 'isolation-before-' + client)
                before = before_samples[-1]
                output = self.shell(client, 'isolation-client-' + client, 'sudo', 'timeout', '25',
                    'ib-conformance', 'client', self.devices[client]['device'], 'fabric-isolation', '18516',
                    self.addresses[foreign], timeout=30)
                result = validate(output, 'fabric-isolation', 'client')
                after_samples = self.quiet_isolation_counters((local, foreign), 'isolation-after-' + client)
                after = after_samples[-1]
                deltas = isolation_counter_evidence(before, after, local, foreign)
                results.append(dict(client=client, metadata_server=foreign, local_receiver=local,
                                    result=result, before=before, after=after, deltas=deltas,
                                    before_samples=before_samples, after_samples=after_samples))
            for server in guards:
                self.shell(server, 'release-guard-' + server, 'sudo', 'touch', release_path)
            guard_results = {name: validate(proc.finish(), 'fabric-isolation', 'server') for name, proc in guards.items()}
            self.passed('independent-fabric-data-containment', receiver_identities=ready,
                        attempts=results, guards=guard_results,
                        counter_source='guest sysfs ports/1/counters via firmware MAD_IFC; no QP traffic',
                        proof='Requests reached and were rejected on the local cable; foreign accepted '
                              'and rejected receive counters stayed unchanged while both INIT guards '
                              'kept their receive buffers and CQs live and unchanged')
        finally:
            for proc in guards.values():
                proc.close()
            for master in (IB[0], IB[2]):
                self.shell(master, master + '-resume-sm', 'sudo', 'systemctl', 'kill',
                           '--kill-whom=main', '--signal=CONT', 'vmctl-infiniband-sm')
        # Identical remote LIDs must return the local cable's GUID, never the
        # other subnet's. Require observed content rather than exit status alone.
        management = {}
        for source, peer, foreign in ((IB[0], IB[1], IB[3]), (IB[2], IB[3], IB[1])):
            output = self.shell(source, source + '-isolated-smp', 'sudo', 'timeout', '15',
                'smpquery', '-C', self.devices[source]['device'], '-P', '1', 'nodeinfo',
                str(self.devices[peer]['lid']), timeout=20)
            compact = output.lower().replace(':', '')
            expected = self.devices[peer]['node_guid'].replace(':', '').lower()
            unrelated = self.devices[foreign]['node_guid'].replace(':', '').lower()
            if expected not in compact or unrelated in compact:
                raise RuntimeError(f'{source}: remote SMP did not identify only its local fabric peer')
            management[source] = dict(peer=peer, lid=self.devices[peer]['lid'], node_guid=self.devices[peer]['node_guid'])
        self.passed('independent-fabric-management-containment', queries=management)
        for pair in (IB[:2], IB[2:]):
            self.wait_pair(pair, 'isolation-recovery')
            self.positive_pair(pair, 'isolation-recovery-' + pair[0])
        if self.ethernet:
            self.ethernet.checkpoint('after-fabric-isolation')

    def lifecycle(self):
        client, server = IB[:2]
        before = {name: self.discover(name) for name in (client, server)}
        old_sm_log = self.shell(client, 'inflight-before-sm-log', 'sudo', 'cat', '/tmp/infiniband-opensm.log')
        minimum_messages = acceptance.subnet_up_count(old_sm_log) + 1
        self.collect_native('before-inflight-stop', IB)
        serving = sending = None
        paused, failed = False, False
        try:
            # Keep SM traffic out of the counter evidence. Resume only after B
            # returns, so an interim one-endpoint sweep cannot satisfy recovery.
            paused = True
            self.shell(client, 'inflight-pause-sm', 'sudo', 'systemctl', 'kill',
                       '--kill-whom=main', '--signal=STOP', 'vmctl-infiniband-sm')
            server_path, client_path = '/tmp/ib-inflight-server-ready.json', '/tmp/ib-inflight-client-ready.json'
            serving = Background(self, 'inflight-stop-server', [self.vm, 'shell', server, '--',
                'sudo', 'timeout', '60', 'env', 'IB_CONFORMANCE_READY_FILE=' + server_path,
                'ib-conformance', 'server', self.devices[server]['device'], 'peer-loss', '18516'], 80)
            self.wait_listener('inflight-stop', server, 18516, serving.process, serving.log)
            sending = Background(self, 'inflight-stop-client', [self.vm, 'shell', client, '--', 'sudo',
                'timeout', '60', 'env', 'IB_CONFORMANCE_READY_FILE=' + client_path,
                'ib-conformance', 'client', self.devices[client]['device'], 'peer-loss', '18516',
                self.addresses[server]], 80)
            server_ready = self.wait_file(server, server_path, 'inflight-confirm-server-ready', serving)
            ready = self.wait_file(client, client_path, 'inflight-confirm-client-ready', sending)
            pre_stop = lifecycle_ready(ready, server_ready, sending, serving)
            if ready['local_lid'] != before[client]['lid'] or server_ready['local_lid'] != before[server]['lid']:
                raise RuntimeError('In-flight readiness does not identify the active fabric LIDs')
            self.report['lifecycle_pre_stop'] = pre_stop
            self.save()
            # Force-stop preserves the VM identity while avoiding a guest
            # driver teardown that could flush WR2 before cable disconnection.
            self.vm_command('inflight-kill-peer', 'kill', server, timeout=90)
            result = validate(sending.finish(), 'peer-loss', 'client')
            if (result['operations'], result['completions'], result['bytes']) != (2, 2, 64):
                raise RuntimeError('In-flight shutdown must fail exactly the admitted second SEND')
            server_output = serving.finish(expected=None)
            shutdown = lifecycle_server_shutdown(server_output, serving.process.returncode)
            self.report['lifecycle_server_shutdown'] = shutdown
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                down = self.discover(client)
                if not down['state'].startswith('4:') and not down['physical_state'].startswith('5:'):
                    break
                time.sleep(1)
            else:
                raise RuntimeError('Survivor did not observe physical link down')
            self.checkpoint('while-primary-peer-stopped')
            self.vm_command('inflight-start-peer', 'start', '--accelerator', 'kvm', server, timeout=120)
            self.wait_guest_ready(server)
            self.vm_command('inflight-recopy', 'cp', str(FIXTURE / 'guest.py'), server + ':/tmp/infiniband-guest.py')
            self.shell(server, 'inflight-setup', 'sudo', 'python3', '/tmp/infiniband-guest.py', 'setup', 'b')
            self.shell(client, 'inflight-resume-sm', 'sudo', 'systemctl', 'kill',
                       '--kill-whom=main', '--signal=CONT', 'vmctl-infiniband-sm')
            paused = False
            after = self.wait_pair(IB[:2], 'inflight-recovery', minimum_messages)
            for name in (client, server):
                for field in ('node_guid', 'port_guid'):
                    if after[name][field] != before[name][field]:
                        raise RuntimeError(f'{name} changed {field} after in-flight peer shutdown')
            self.positive_pair(IB[:2], 'inflight-fresh-recovery')
            self.passed('inflight-peer-stop-and-recovery', readiness=ready, client_result=result,
                        action='kill', pre_stop=pre_stop, server_shutdown=shutdown, before=before, after=after,
                        survivor_link_down=down)
        except BaseException:
            failed = True
            raise
        finally:
            errors = []
            for process in (sending, serving):
                if process is not None:
                    try:
                        process.close()
                    except Exception as error:
                        errors.append(str(error))
            if paused:
                try:
                    self.shell(client, 'inflight-resume-sm-cleanup', 'sudo', 'systemctl', 'kill',
                               '--kill-whom=main', '--signal=CONT', 'vmctl-infiniband-sm')
                except Exception as error:
                    errors.append(str(error))
            if errors:
                self.report.setdefault('phase_cleanup_errors', []).append(dict(phase='lifecycle', errors=errors))
                if not failed:
                    raise RuntimeError(f'Lifecycle cleanup failed: {errors}')

    def faults(self):
        for profile in FAULTS:
            label = profile[0]
            self.start_stack(FAULT, topology(FIXTURE.parents[1], self.architecture, fault=profile))
            failed = False
            try:
                self.setup_hcas(FAULT_VMS)
                self.advanced(FAULT_VMS[1], FAULT_VMS[0], profile[-1], 'fault-' + label)
                logs = self.collect_native('fault-' + label, FAULT_VMS)
                injected = fault_evidence('\n'.join(logs.values()), profile)
                self.positive_pair(FAULT_VMS, 'fault-' + label + '-fresh-recovery')
                for name in FAULT_VMS:
                    found = self.discover(name)
                    if not found['state'].startswith('4:'):
                        raise RuntimeError(f'{name}: data fault disrupted subnet management')
                self.checkpoint('after-fault-' + label)
                self.passed('fault-' + label + '-injection-and-recovery', injections=injected)
            except BaseException:
                failed = True
                raise
            finally:
                errors = []
                try:
                    self.collect_logs('fault-' + label, FAULT_VMS)
                except Exception as error:
                    errors.append(str(error))
                try:
                    self.down(FAULT)
                except Exception as error:
                    errors.append(str(error))
                if errors:
                    self.report.setdefault('phase_cleanup_errors', []).append(dict(phase=label, errors=errors))
                    if not failed:
                        raise RuntimeError(f'{label} cleanup failed: {errors}')

    def collect_logs(self, label, names):
        errors = []
        try:
            self.collect_native(label, names)
        except Exception as error:
            errors.append(str(error))
        present = {machine['name'] for machine in self.inventory(label + '-collection-inventory')['machines']}
        for name in names:
            if name not in present:
                continue
            for kind, action in (('kernel', lambda: self.shell(name, label + '-' + name + '-kernel', 'sudo', 'dmesg', timeout=15)),
                                 ('serial', lambda: self.vm_command(label + '-' + name + '-serial', 'logs', name, timeout=15))):
                try:
                    action()
                except Exception as error:
                    errors.append(f'{name} {kind}: {error}')
            if name in self.devices and name.endswith(('-a', '-c')):
                try:
                    self.shell(name, label + '-' + name + '-opensm', 'sudo', 'cat', '/tmp/infiniband-opensm.log', timeout=15)
                except Exception as error:
                    errors.append(str(error))
        if errors:
            self.report.setdefault('collection_errors', []).extend(errors)

    def execute(self):
        cleanup_errors = []
        try:
            self.vm_command('version', 'version', '--format', 'json')
            self.vm_command('doctor', 'doctor', timeout=120)
            before = self.inventory('inventory-before')
            reserved = set((*IB, *ETH, *FAULT_VMS))
            if reserved.intersection(machine['name'] for machine in before['machines']):
                raise RuntimeError('An extended fixture VM already exists; refusing ownership')
            stacks = self.vm_command('stacks-before', 'stack', 'list')
            if any(line.split()[:1] in ([MAIN], [FAULT]) for line in stacks.splitlines()):
                raise RuntimeError('An extended fixture stack already exists; refusing ownership')
            self.record_sources()
            self.vm_command('image-layers', 'image', 'layers', f'infiniband/guest-{self.architecture}:latest')
            self.start_stack(MAIN, topology(FIXTURE.parents[1], self.architecture, ethernet=self.with_ethernet))
            self.setup_hcas(IB)
            if len({self.devices[name]['port_guid'] for name in IB}) != 4:
                raise RuntimeError('Independent fabric endpoints must have four distinct GUIDs')
            if self.with_ethernet:
                from coexistence_host import Ethernet
                self.ethernet = Ethernet(self)
                self.ethernet.start()
            # Keep both fabrics' initial allocation histories identical before
            # the deliberate LID/QPN collision test.
            for pair in (IB[:2], IB[2:]):
                self.positive_pair(pair, 'initial-' + pair[0])
            if 'isolation' in self.groups:
                self.isolation()
            if 'resources' in self.groups:
                self.resources()
            if 'lifecycle' in self.groups:
                self.lifecycle()
            if 'faults' in self.groups:
                self.faults()
            if self.ethernet:
                self.ethernet.finish()
                self.passed('mlx5-ethernet-continuous-integrity')
            self.report['status'] = 'passed'
        except (Exception, KeyboardInterrupt) as error:
            self.report.update(status='failed', error=str(error))
        finally:
            if self.ethernet:
                try:
                    self.ethernet.close()
                except Exception as error:
                    cleanup_errors.append(str(error))
            for process in self.background:
                try:
                    process.close()
                except Exception as error:
                    cleanup_errors.append(str(error))
            for name, (_, names) in list(self.owned.items())[::-1]:
                try:
                    self.collect_logs('final-' + name, names)
                except Exception as error:
                    self.report.setdefault('collection_errors', []).append(str(error))
                try:
                    self.down(name)
                except Exception as error:
                    cleanup_errors.append(str(error))
            if cleanup_errors:
                self.report.update(status='failed', cleanup_errors=cleanup_errors)
            if self.report.get('collection_errors'):
                self.report['status'] = 'failed'
            self.report['cleanup'] = 'failed' if cleanup_errors else ('passed' if self.ever_owned else 'not_needed')
            self.report['finished'] = datetime.now(timezone.utc).isoformat()
            self.save()
        return self.report['status'] == 'passed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--group', choices=GROUPS, action='append', help='Run selected groups; default: every group')
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, acceptance.interruption_handler)
    vm = acceptance.require_host()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    success = ExtendedRun(output, vm, tuple(dict.fromkeys(args.group or GROUPS))).execute()
    print(f'InfiniBand extended {"passed" if success else "failed"}: {output / "report.json"}')
    return 0 if success else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f'Extended InfiniBand fixture cannot run: {error}', file=sys.stderr)
        sys.exit(1)
