#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Expose the installed OS's real SSH server to vm shell over virtio-vsock."""
import logging
import select
import socket
import threading


def relay(left, right):
    peers = {left: right, right: left}
    while peers:
        for source in select.select(list(peers), [], [])[0]:
            destination = peers[source]
            data = source.recv(65536)
            if data:
                destination.sendall(data)
            else:
                destination.shutdown(socket.SHUT_WR)
                del peers[source]


def connection(client):
    try:
        with client, socket.create_connection(('127.0.0.1', 22), timeout=10) as server:
            server.settimeout(None)
            relay(client, server)
    except OSError:
        logging.exception('VM SSH transport connection failed')


def serve():
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as listener:
        listener.bind((socket.VMADDR_CID_ANY, 22))
        listener.listen(16)
        while True:
            client, peer = listener.accept()
            # Only the hypervisor transport may reach this guest management port.
            if peer[0] != socket.VMADDR_CID_HOST:
                client.close()
                continue
            threading.Thread(target=connection, args=(client,), daemon=True).start()


if __name__ == '__main__':
    serve()
