#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Guest-only Ethernet integrity stream for the isolated mlx5 coexistence pair.

Copy this file to each dedicated Ethernet guest. Run setup a/b, then server b
and client a with separate --ready-file and --status-file paths. Once every IB
fault phase finishes, create the client's initially absent --stop-file. Both
processes must report passed with matching rounds, bytes, and opposite digests.
No packet retry or reconnect is permitted; deadline expiry is a failure.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import tempfile
import time

ENDPOINTS = {
    'a': {'mac': '02:49:50:00:00:ff', 'address': '198.18.50.1', 'peer': '198.18.50.2'},
    'b': {'mac': '02:49:50:00:01:ff', 'address': '198.18.50.2', 'peer': '198.18.50.1'},
}
HEADER = struct.Struct('!4sBQI')
MAGIC = b'EIBC'
SIZES = (64, 1400, 4097, 65536)
REQUEST, RESPONSE, FINISH, ACK = 1, 2, 3, 4


def utc():
    return datetime.now(timezone.utc).isoformat()


def command(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT, timeout=20)


def endpoint(role, sysroot=Path('/sys')):
    expected = ENDPOINTS[role]
    matches = []
    for interface in (sysroot / 'class/net').iterdir():
        if (interface / 'address').read_text().strip().lower() != expected['mac']:
            continue
        pci = (interface / 'device').resolve(strict=True)
        driver = (pci / 'driver').resolve(strict=True).name
        actual = ((pci / 'vendor').read_text().strip(),
                  (pci / 'device').read_text().strip(), driver,
                  (interface / 'type').read_text().strip())
        if actual != ('0x15b3', '0xa2dc', 'mlx5_core', '1'):
            raise RuntimeError(f'{interface.name}: expected mlx5 Ethernet 15b3:a2dc, got {actual}')
        matches.append(dict(expected, role=role, interface=interface.name,
                            pci=pci.name, driver=driver))
    if len(matches) != 1:
        raise RuntimeError(f'Expected one dedicated mlx5 Ethernet MAC {expected["mac"]}; found {matches}')
    return matches[0]


def setup(role):
    command('modprobe', 'mlx5_core')
    command('udevadm', 'settle', '--timeout=15')
    info = endpoint(role)
    name = info['interface']
    defaults = json.loads(command('ip', '-j', 'route', 'show', 'default'))
    if any(route.get('dev') == name for route in defaults):
        raise RuntimeError(f'{name} is a default-route interface; refusing to repurpose it')
    addresses = json.loads(command('ip', '-j', 'address', 'show', 'dev', name))[0]['addr_info']
    if any(item['family'] == 'inet' and item['local'] != info['address'] for item in addresses):
        raise RuntimeError(f'{name} already has an unrelated IPv4 address')
    # Scope networkd and IPv6 changes to this exact disposable Ethernet MAC.
    config = Path(f'/run/systemd/network/00-infiniband-ethernet-{role}.network')
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'[Match]\nMACAddress={info["mac"]}\n\n[Link]\nUnmanaged=yes\n')
    command('networkctl', 'reload')
    command('networkctl', 'reconfigure', name)
    command('devlink', 'dev', 'param', 'set', 'pci/' + info['pci'],
            'name', 'flow_steering_mode', 'value', 'dmfs', 'cmode', 'runtime')
    ipv6 = Path('/proc/sys/net/ipv6/conf') / name / 'disable_ipv6'
    if ipv6.exists():
        ipv6.write_text('1')
    command('ip', 'link', 'set', 'dev', name, 'mtu', '1500', 'up')
    command('ip', 'address', 'replace', info['address'] + '/30', 'dev', name)
    deadline = time.monotonic() + 15
    while (Path('/sys/class/net') / name / 'carrier').read_text().strip() != '1':
        if time.monotonic() >= deadline:
            raise RuntimeError(f'{name}: mlx5 Ethernet carrier did not become ready within 15s')
        time.sleep(.1)
    validate_route(info)
    return dict(info, status='configured', kernel=os.uname().release)


def validate_route(info):
    routes = json.loads(command('ip', '-j', 'route', 'get', info['peer'], 'from', info['address']))
    if (len(routes) != 1 or routes[0].get('dev') != info['interface'] or
            routes[0].get('gateway') or routes[0].get('type') in ('local', 'unreachable')):
        raise RuntimeError(f'Ethernet peer route must use only {info["interface"]}: {routes}')


def bound_socket(info, port):
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                              info['interface'].encode() + b'\0')
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        connection.bind((info['address'], port))
        return connection
    except BaseException:
        connection.close()
        raise


def remaining(deadline, maximum=5):
    value = deadline - time.monotonic()
    if value <= 0:
        raise RuntimeError('Ethernet stream exceeded its overall deadline before the finish handshake')
    return min(maximum, value)


def receive(connection, length, deadline):
    parts = []
    while length:
        connection.settimeout(remaining(deadline))
        data = connection.recv(length)
        if not data:
            raise RuntimeError('Ethernet TCP stream ended before the expected payload')
        parts.append(data)
        length -= len(data)
    return b''.join(parts)


def payload(kind, sequence):
    size = SIZES[sequence % len(SIZES)]
    return hashlib.shake_256(f'vmctl-mlx5-ethernet:{kind}:{sequence}:{size}'.encode()).digest(size)


def send_frame(connection, kind, sequence, data, deadline):
    connection.settimeout(remaining(deadline))
    connection.sendall(HEADER.pack(MAGIC, kind, sequence, len(data)) + data)


def read_frame(connection, kinds, sequence, deadline):
    magic, kind, actual_sequence, length = HEADER.unpack(receive(connection, HEADER.size, deadline))
    if magic != MAGIC or kind not in kinds or actual_sequence != sequence:
        raise RuntimeError(f'Ethernet frame identity mismatch: {magic!r}, kind={kind}, sequence={actual_sequence}')
    expected_length = 0 if kind in (FINISH, ACK) else SIZES[sequence % len(SIZES)]
    if length != expected_length:
        raise RuntimeError(f'Ethernet frame length mismatch: expected {expected_length}, received {length}')
    data = receive(connection, length, deadline)
    if kind not in (FINISH, ACK) and data != payload(kind, sequence):
        raise RuntimeError(f'Ethernet payload corruption at sequence {sequence}, direction {kind}')
    return kind, data


def atomic_json(path, value):
    if path is None:
        return
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix='.' + path.name,
                                     delete=False) as temporary:
        name = temporary.name
        json.dump(value, temporary, sort_keys=True)
        temporary.write('\n')
    try:
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class Progress:
    def __init__(self, info, mode, status_file=None, ready_file=None):
        self.status_file, self.ready_file = status_file, ready_file
        self.tx_hash, self.rx_hash = hashlib.sha256(), hashlib.sha256()
        self.last_publish = 0
        self.state = dict(info, mode=mode, status='starting', started=utc(),
                          rounds=0, tx_bytes=0, rx_bytes=0)

    def publish(self, status):
        self.state.update(status=status, updated=utc(), tx_sha256=self.tx_hash.hexdigest(),
                          rx_sha256=self.rx_hash.hexdigest())
        atomic_json(self.status_file, self.state)
        print(json.dumps(self.state, sort_keys=True), flush=True)
        self.last_publish = time.monotonic()
        if status == 'ready':
            atomic_json(self.ready_file, self.state)

    def record(self, sent, received):
        self.tx_hash.update(sent)
        self.rx_hash.update(received)
        self.state['rounds'] += 1
        self.state['tx_bytes'] += len(sent)
        self.state['rx_bytes'] += len(received)
        if time.monotonic() - self.last_publish >= 1:
            self.publish('running')


def stopped(path):
    if path is None or not path.exists():
        return False
    if not stat.S_ISREG(path.lstat().st_mode):
        raise RuntimeError(f'Ethernet stop marker must be a regular file: {path}')
    return True


def client_stream(connection, progress, deadline, stop_file, interval=.1):
    sequence = 0
    while True:
        request = payload(REQUEST, sequence)
        send_frame(connection, REQUEST, sequence, request, deadline)
        _, response = read_frame(connection, (RESPONSE,), sequence, deadline)
        progress.record(request, response)
        sequence += 1
        if stopped(stop_file):
            send_frame(connection, FINISH, sequence, b'', deadline)
            read_frame(connection, (ACK,), sequence, deadline)
            return
        time.sleep(min(interval, remaining(deadline)))


def server_stream(connection, progress, deadline):
    sequence = 0
    while True:
        kind, request = read_frame(connection, (REQUEST, FINISH), sequence, deadline)
        if kind == FINISH:
            if sequence == 0:
                raise RuntimeError('Ethernet stream finished without transferring any payload')
            send_frame(connection, ACK, sequence, b'', deadline)
            return
        response = payload(RESPONSE, sequence)
        send_frame(connection, RESPONSE, sequence, response, deadline)
        progress.record(response, request)
        sequence += 1


def connected_endpoints(connection, info):
    local, peer = connection.getsockname(), connection.getpeername()
    bound = connection.getsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, 256)
    if (local[0] != info['address'] or peer[0] != info['peer'] or
            bound.rstrip(b'\0').decode() != info['interface']):
        raise RuntimeError(f'Ethernet socket escaped its dedicated interface: local={local}, '
                           f'peer={peer}, device={bound!r}')
    return {'local_endpoint': list(local), 'peer_endpoint': list(peer),
            'bound_interface': info['interface']}


def run_stream(args):
    deadline = time.monotonic() + args.seconds
    info = endpoint(args.role)
    validate_route(info)
    progress = Progress(info, args.action, args.status_file, args.ready_file)
    try:
        with bound_socket(info, args.port if args.action == 'server' else 0) as connection:
            if args.action == 'server':
                connection.listen(1)
                progress.publish('ready')
                connection.settimeout(remaining(deadline, 30))
                accepted, peer = connection.accept()
                with accepted:
                    if peer[0] != info['peer']:
                        raise RuntimeError(f'Unexpected Ethernet peer {peer[0]}')
                    progress.state.update(connected_endpoints(accepted, info))
                    server_stream(accepted, progress, deadline)
            else:
                connection.settimeout(remaining(deadline))
                connection.connect((info['peer'], args.port))
                progress.state.update(connected_endpoints(connection, info))
                progress.publish('ready')
                client_stream(connection, progress, deadline, args.stop_file)
        progress.publish('passed')
    except BaseException as error:
        progress.state['error'] = str(error)
        progress.publish('failed')
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('setup', 'server', 'client'))
    parser.add_argument('role', choices=tuple(ENDPOINTS))
    parser.add_argument('--seconds', type=int, default=600)
    parser.add_argument('--port', type=int, default=18590)
    parser.add_argument('--ready-file', type=Path)
    parser.add_argument('--status-file', type=Path)
    parser.add_argument('--stop-file', type=Path)
    args = parser.parse_args()
    if not 5 <= args.seconds <= 3600 or not 1024 <= args.port <= 65535:
        parser.error('seconds must be 5..3600 and port must be 1024..65535')
    if args.action == 'client' and args.stop_file is None:
        parser.error('client requires --stop-file; the parent creates it after all IB fault phases')
    paths = [path for path in (args.ready_file, args.status_file, args.stop_file) if path is not None]
    if len(set(paths)) != len(paths):
        parser.error('ready, status, and stop files must be distinct')
    for path in paths:
        if not path.is_absolute() or not path.parent.is_dir() or path.exists() or path.is_symlink():
            parser.error(f'evidence paths must be new absolute files in existing directories: {path}')
    if args.action == 'setup':
        print(json.dumps(setup(args.role), sort_keys=True))
    else:
        run_stream(args)


if __name__ == '__main__':
    main()
