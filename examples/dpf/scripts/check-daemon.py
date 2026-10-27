#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Verify the installed client against the daemon, including launcher services."""
import hashlib
from pathlib import Path
import subprocess
import sys


def digest(path):
    checksum = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1 << 20), b''):
            checksum.update(block)
    return checksum.digest()


def verify_sdk(metadata):
    expected = 'github.com/nvidia-dev/vmctl'
    modules = [fields[1] for line in metadata.splitlines()
               if len(fields := line.split()) >= 2 and fields[0] == 'mod']
    if modules != [expected]:
        actual = ', '.join(modules) or 'missing module metadata'
        raise ValueError(f'vm device SDK module is {actual}; expected {expected}. '
                         'Update the client and daemon together before building these devices.')


def verify(client, group, proc=Path('/proc')):
    candidates = []
    for pid in (group / 'cgroup.procs').read_text().split():
        if not pid.isdecimal():
            raise ValueError('invalid PID in daemon service cgroup')
        process = proc / pid
        try:
            args = (process / 'cmdline').read_bytes().split(b'\0')
        except PermissionError:
            # A root-owned launcher can be unreadable; the user daemon is not.
            continue
        except FileNotFoundError:
            continue
        if len(args) > 1 and args[1] == b'daemon':
            candidates.append(process / 'exe')
    if len(candidates) != 1:
        raise ValueError(f'expected one vm daemon in its service cgroup; found {len(candidates)}')
    daemon = candidates[0]
    if digest(client) != digest(daemon):
        raise ValueError(f'vm client and daemon differ: {client} / {daemon.resolve()}')
    return daemon.resolve()


if __name__ == '__main__':
    try:
        group = subprocess.check_output(['systemctl', '--user', 'show',
            'vm-daemon.service', '-p', 'ControlGroup', '--value'], text=True).strip()
        if not group.startswith('/') or group == '/' or '..' in Path(group).parts:
            raise ValueError('vm-daemon.service has no valid service cgroup')
        daemon = verify(Path(sys.argv[1]), Path('/sys/fs/cgroup') / group.lstrip('/'))
        verify_sdk(subprocess.check_output(['go', 'version', '-m', sys.argv[1]], text=True))
        print(f'Client matches running daemon: {daemon}')
    except (OSError, ValueError, IndexError, subprocess.CalledProcessError) as error:
        sys.exit(f'Cannot verify vm daemon: {error}')
