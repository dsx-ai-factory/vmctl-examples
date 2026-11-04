#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Verify native DOCA rules using independently constructed and captured packets."""
import argparse
import json
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
CASES = ('forward', 'drop', 'rewrite', 'route')

def checksum(data):
    data += b'\0' * (len(data) % 2)
    value = sum(struct.unpack(f'!{len(data)//2}H', data))
    while value >> 16:
        value = (value & 65535) + (value >> 16)
    return (~value) & 65535

def packet(index, rewritten=False, vendor=False, sf_destination=False):
    payload = b'MLX5QUAL:' + CASES[index].encode()
    src, dst, sport, dport, ttl = '192.0.2.10', '198.51.100.10', 1234, 10001+index, 64
    smac, dmac, protocol = '02dca0000101', '02dca0000010', 17
    if index == 3:
        src, dst = '10.10.0.2', '10.20.0.2'
    if rewritten and index >= 2:
        smac = '02dca0000055'
    if rewritten and index == 2:
        src, dst, sport, dport = '203.0.113.10', '203.0.113.20', 20003, 20004
    if rewritten and index == 3:
        ttl = 63
    if vendor:
        src, dst, dport, protocol = ('1.2.3.4', '8.8.8.8', 80, 6) if index == 0 else ('1.2.3.5', '8.8.8.9', 80, 6)
        if index != 0:
            dmac = '02dca0000021'
    if sf_destination:
        dmac = '02dca0000021'
    ips = socket.inet_aton(src) + socket.inet_aton(dst)
    if vendor:
        transport = struct.pack('!HHIIBBHHH', sport, dport, 123, 0, 80, 2, 4096, 0, 0) + payload
        at = 16
    else:
        transport = struct.pack('!HHHH', sport, dport, 8+len(payload), 0) + payload
        at = 6
    check = checksum(ips + struct.pack('!BBH', 0, protocol, len(transport)) + transport)
    if protocol == 17 and check == 0:
        check = 65535
    transport = transport[:at] + struct.pack('!H', check) + transport[at+2:]
    ip = struct.pack('!BBHHHBBH', 69, 0, 20+len(transport), 123, 0, ttl, protocol, 0) + ips
    ip = ip[:10] + struct.pack('!H', checksum(ip)) + ip[12:]
    return bytes.fromhex(dmac+smac) + b'\x08\x00' + ip + transport

class Lab:
    def __init__(self, options):
        self.options = options
        self.root = Path(options.artifacts).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.processes = []
        self.app = None
        self.log = self.root / 'sdk.log'

    def guest(self, role, *args):
        return ['vm', 'shell', f'{self.options.prefix}-{role}', '--', *args]

    def run(self, args):
        return subprocess.run(args, check=True, text=True, capture_output=True)

    def spawn(self, args, path, interactive=False):
        handle = path.open('w')
        try:
            process = subprocess.Popen(args, stdin=subprocess.PIPE if interactive else subprocess.DEVNULL,
                                       stdout=handle, stderr=subprocess.STDOUT, text=True)
        except OSError:
            handle.close()
            raise
        self.processes.append((process, handle))
        return process

    def wait_text(self, path, expected, process, start=0, timeout=45):
        end = time.monotonic() + timeout
        while expected not in path.read_text()[start:]:
            if process.poll() is not None or time.monotonic() > end:
                raise RuntimeError(f'waiting for {expected}; log: {path}\n{path.read_text()}')
            time.sleep(.1)

    def command(self, command, marker):
        start = len(self.log.read_text())
        self.app.stdin.write(command+'\n')
        self.app.stdin.flush()
        self.wait_text(self.log, marker, self.app, start)
        return self.log.read_text()[start:]

    def counters(self):
        output = self.command('stats', 'MLX5_FLOW_STATS_DONE')
        return {name: (int(packets), int(size)) for name, packets, size in
                re.findall(r'COUNTER (\w+) packets=(\d+) bytes=(\d+)', output)}

    def wait_counters(self, expected):
        deadline = time.monotonic() + 10
        while True:
            actual = self.counters()
            if all(actual.get(key) == value for key, value in expected.items()):
                return
            if time.monotonic() >= deadline:
                raise AssertionError(f'counter mismatch; expected {expected}; actual {actual}; log {self.log}')
            time.sleep(.5)

    def send(self, indices, vendor=False, sf_destination=False):
        self.run(self.guest('peer', 'sudo', 'python3', '/tmp/mlx5-packets.py', 'send', 'enp0s3',
                            json.dumps([packet(i, vendor=vendor, sf_destination=sf_destination).hex() for i in indices])))

    def phase(self, name, indices, host, sf, vendor=False, sf_destination=False):
        receivers = []
        for role, interface in [('host', 'ens18np0'), ('dpu', self.sf)]:
            path = self.root / f'{name}-{role}.jsonl'
            process = self.spawn(self.guest(role, 'sudo', 'python3', '-u', '/tmp/mlx5-packets.py', 'capture', interface, '60'), path, interactive=True)
            receivers.append((process, path))
        for process, path in receivers:
            self.wait_text(path, 'READY', process)
        self.send(indices, vendor, sf_destination)
        time.sleep(.5)
        for process, path in receivers:
            process.stdin.write('stop\n')
            process.stdin.flush()
        for (process, path), expected in zip(receivers, (host, sf)):
            if process.wait(timeout=20):
                raise RuntimeError(path.read_text())
            actual = json.loads(path.read_text().splitlines()[-1])
            want = sorted(frame.hex() for frame in expected for _ in range(3))
            if sorted(actual) != want:
                raise AssertionError(f'{name}: packet mismatch in {path}\nexpected={want}\nactual={actual}')
        print(f'PASS {name}', flush=True)

    def prepare(self):
        for role in ('host', 'dpu', 'peer'):
            self.run(['vm', 'cp', str(HERE/'packets.py'), f'{self.options.prefix}-{role}:/tmp/mlx5-packets.py'])
        result = self.run(self.guest('dpu', 'sudo', 'mlx5-flow-prepare'))
        config = json.loads(result.stdout.splitlines()[-1])
        self.sf = config['sf']
        self.reps = config['representors']

    def verify(self):
        self.prepare()
        binary = '/usr/local/bin/doca_flow_switch_single' if self.options.vendor else self.options.binary
        args = self.guest('dpu', 'sudo', binary, '-l', '0-1', '--', '-r', self.reps[0], '-r', self.reps[1])
        self.app = self.spawn(args, self.log, interactive=not self.options.vendor)
        if self.options.vendor:
            self.wait_text(self.log, 'Wait 15 seconds', self.app)
            self.phase('vendor-switch', [0, 1], [packet(0, vendor=True)], [packet(1, vendor=True)], vendor=True)
        else:
            self.wait_text(self.log, 'MLX5_FLOW_READY', self.app)
            self.phase('forward-drop-rewrite-route', range(4), [packet(i, True) for i in (0, 2, 3)], [])
            expected = {name: (3, 3*len(packet(i))) for i, name in enumerate(CASES)}
            self.wait_counters(expected)
            self.command('sf', 'MLX5_FLOW_CHANGED sf')
            self.phase('update-output', [0], [], [packet(0, sf_destination=True)], sf_destination=True)
            self.command('remove', 'MLX5_FLOW_CHANGED remove')
            self.phase('remove-entry', [0], [], [])
            if 'forward' in self.counters():
                raise AssertionError('removed entry still queryable')
            self.command('add', 'MLX5_FLOW_CHANGED add')
            if self.counters()['forward'] != (0, 0):
                raise AssertionError('replacement counter did not start at zero')
            self.phase('recreate-entry', [0], [packet(0)], [])
            self.wait_counters({'forward': (3, 3*len(packet(0)))})
            self.app.stdin.write('quit\n')
            self.app.stdin.flush()
        if self.app.wait(timeout=25):
            raise RuntimeError(self.log.read_text())
        print('MLX5_DOCA_VENDOR_PASSED' if self.options.vendor else 'MLX5_DOCA_FLOW_PASSED')

    def close(self):
        for process, handle in reversed(self.processes):
            if process.poll() is None:
                if process is self.app and process.stdin:
                    try:
                        process.stdin.write('quit\n')
                        process.stdin.flush()
                    except BrokenPipeError as error:
                        print(f'warning: SDK process closed its input during cleanup: {error}', file=sys.stderr)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            handle.close()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', default='mlx5-doca')
    parser.add_argument('--binary', default='/usr/local/bin/mlx5-flow-qualify')
    parser.add_argument('--artifacts', default=str(HERE/'.artifacts/flow'))
    parser.add_argument('--vendor', action='store_true')
    parser.add_argument('--send', choices=CASES, help='send three packets to a manually running SDK application')
    options = parser.parse_args()
    lab = Lab(options)
    try:
        if options.send:
            lab.run(['vm', 'cp', str(HERE/'packets.py'), f'{options.prefix}-peer:/tmp/mlx5-packets.py'])
            lab.send([CASES.index(options.send)])
        else:
            lab.verify()
    finally:
        lab.close()

if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(f'DOCA verification failed\n  command: {" ".join(error.cmd)}\n  system error: {error.stderr or error.stdout}', file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, RuntimeError, AssertionError, subprocess.TimeoutExpired) as error:
        print(f'DOCA verification failed\n  problem: {error}', file=sys.stderr)
        sys.exit(1)
