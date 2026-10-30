#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Host-safe checks of Ethernet ownership and continuous integrity verification."""
import importlib.util
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

SPEC = importlib.util.spec_from_file_location(
    'coexistence', Path(__file__).resolve().parents[2] / 'coexistence.py')
COEXISTENCE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COEXISTENCE)


class Incoming:
    def __init__(self, data):
        self.data = io.BytesIO(data)
        self.timeouts = []

    def settimeout(self, value):
        self.timeouts.append(value)

    def recv(self, size):
        return self.data.read(min(size, 17))


class CoexistenceTests(unittest.TestCase):
    def test_discovery_requires_exact_mac_native_pci_and_stock_driver(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            net = root / 'class/net/enp1s0'
            pci = root / 'devices/pci/0000:01:00.0'
            driver = root / 'bus/pci/drivers/mlx5_core'
            net.mkdir(parents=True)
            pci.mkdir(parents=True)
            driver.mkdir(parents=True)
            (net / 'device').symlink_to(pci)
            (pci / 'driver').symlink_to(driver)
            (net / 'address').write_text(COEXISTENCE.ENDPOINTS['a']['mac'])
            (net / 'type').write_text('1')
            (pci / 'vendor').write_text('0x15b3')
            (pci / 'device').write_text('0xa2dc')
            info = COEXISTENCE.endpoint('a', root)
            self.assertEqual(info['interface'], 'enp1s0')
            (pci / 'device').write_text('0x1017')
            with self.assertRaisesRegex(RuntimeError, 'expected mlx5 Ethernet'):
                COEXISTENCE.endpoint('a', root)
            (net / 'address').write_text('02:49:42:00:00:01')
            with self.assertRaisesRegex(RuntimeError, 'Expected one dedicated'):
                COEXISTENCE.endpoint('a', root)

    def test_route_and_socket_cannot_substitute_management_interface(self):
        info = dict(COEXISTENCE.ENDPOINTS['a'], interface='enp1s0')
        with patch.object(COEXISTENCE, 'command', return_value='[{"dev":"enp1s0"}]'):
            COEXISTENCE.validate_route(info)
        for route in ({'dev': 'management0'}, {'dev': 'enp1s0', 'gateway': '198.18.50.3'},
                      {'dev': 'enp1s0', 'type': 'local'}):
            with patch.object(COEXISTENCE, 'command', return_value=json.dumps([route])):
                with self.assertRaisesRegex(RuntimeError, 'must use only'):
                    COEXISTENCE.validate_route(info)
        connection = Mock()
        connection.getsockname.return_value = (info['address'], 12345)
        connection.getpeername.return_value = (info['peer'], 18590)
        connection.getsockopt.return_value = b'enp1s0\0'
        with patch.object(COEXISTENCE.socket, 'SO_BINDTODEVICE', 25, create=True), \
             patch.object(COEXISTENCE.socket, 'socket', return_value=connection):
            COEXISTENCE.bound_socket(info, 0)
            connection.setsockopt.assert_any_call(socket.SOL_SOCKET, 25, b'enp1s0\0')
            connection.bind.assert_called_once_with((info['address'], 0))
            actual = COEXISTENCE.connected_endpoints(connection, info)
            self.assertEqual(actual['bound_interface'], 'enp1s0')
            connection.getsockopt.return_value = b'management0\0'
            with self.assertRaisesRegex(RuntimeError, 'escaped its dedicated interface'):
                COEXISTENCE.connected_endpoints(connection, info)

    def test_frame_checks_payload_sequence_length_and_truncation(self):
        data = COEXISTENCE.payload(COEXISTENCE.REQUEST, 3)
        header = COEXISTENCE.HEADER.pack(COEXISTENCE.MAGIC, COEXISTENCE.REQUEST, 3, len(data))
        stream = Incoming(header + data)
        _, actual = COEXISTENCE.read_frame(stream, (COEXISTENCE.REQUEST,), 3, time.monotonic() + 10)
        self.assertEqual(actual, data)
        self.assertTrue(all(0 < timeout <= 5 for timeout in stream.timeouts))
        for corrupt in (header + data[:-1], header + b'X' + data[1:],
                        COEXISTENCE.HEADER.pack(COEXISTENCE.MAGIC, 1, 4, len(data)) + data,
                        COEXISTENCE.HEADER.pack(COEXISTENCE.MAGIC, 1, 3, 0xffffffff)):
            with self.assertRaises(RuntimeError):
                COEXISTENCE.read_frame(Incoming(corrupt), (1,), 3, time.monotonic() + 10)
        with self.assertRaisesRegex(RuntimeError, 'overall deadline'):
            COEXISTENCE.receive(Incoming(header), 1, time.monotonic() - 1)

    def test_stream_continues_until_stop_and_returns_matching_bidirectional_digests(self):
        with tempfile.TemporaryDirectory() as directory, patch('builtins.print'):
            root = Path(directory)
            stop = root / 'stop'
            client = COEXISTENCE.Progress({'interface': 'dedicated'}, 'client', root / 'client.json')
            server = COEXISTENCE.Progress({'interface': 'dedicated'}, 'server', root / 'server.json')
            original = client.record

            def record(sent, received):
                original(sent, received)
                if client.state['rounds'] == 8:
                    stop.touch()

            client.record = record
            errors = []
            left, right = socket.socketpair()
            deadline = time.monotonic() + 5

            def serve():
                try:
                    COEXISTENCE.server_stream(right, server, deadline)
                except BaseException as error:
                    errors.append(error)

            with left, right:
                worker = threading.Thread(target=serve)
                worker.start()
                try:
                    COEXISTENCE.client_stream(left, client, deadline, stop, interval=0)
                finally:
                    worker.join(timeout=5)
                self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            client.publish('passed')
            server.publish('passed')
            self.assertEqual(client.state['rounds'], 8)
            self.assertEqual(client.state['rounds'], server.state['rounds'])
            self.assertEqual(client.state['tx_bytes'], 2 * sum(COEXISTENCE.SIZES))
            self.assertEqual(client.state['tx_bytes'], server.state['rx_bytes'])
            self.assertEqual(client.state['tx_sha256'], server.state['rx_sha256'])
            self.assertEqual(client.state['rx_sha256'], server.state['tx_sha256'])
            self.assertNotEqual(client.state['tx_sha256'], client.state['rx_sha256'])
            self.assertEqual(json.loads((root / 'client.json').read_text())['status'], 'passed')

    def test_progress_files_preserve_ready_and_terminal_failure_evidence(self):
        with tempfile.TemporaryDirectory() as directory, patch('builtins.print'):
            root = Path(directory)
            progress = COEXISTENCE.Progress({'interface': 'enp1s0'}, 'client',
                                            root / 'status.json', root / 'ready.json')
            progress.publish('ready')
            progress.record(b'forward', b'reverse')
            progress.state['error'] = 'injected connection failure'
            progress.publish('failed')
            self.assertEqual(json.loads((root / 'ready.json').read_text())['status'], 'ready')
            final = json.loads((root / 'status.json').read_text())
            self.assertEqual(final['status'], 'failed')
            self.assertEqual(final['error'], 'injected connection failure')
            self.assertEqual(final['rounds'], 1)
            self.assertEqual(final['tx_bytes'], 7)
            self.assertEqual(set(item.name for item in root.iterdir()), {'ready.json', 'status.json'})

    def test_finish_without_payload_and_symlink_stop_are_rejected(self):
        header = COEXISTENCE.HEADER.pack(COEXISTENCE.MAGIC, COEXISTENCE.FINISH, 0, 0)
        with self.assertRaisesRegex(RuntimeError, 'without transferring'):
            COEXISTENCE.server_stream(Incoming(header), None, time.monotonic() + 10)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'target'
            target.touch()
            stop = Path(directory) / 'stop'
            stop.symlink_to(target)
            with self.assertRaisesRegex(RuntimeError, 'regular file'):
                COEXISTENCE.stopped(stop)


if __name__ == '__main__':
    unittest.main()
