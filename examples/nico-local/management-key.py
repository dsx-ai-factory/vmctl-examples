#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Read the shared public management key from the deployed tenant machines."""
import base64
import json
import os
import subprocess


def management_key(count, vm):
    keys = set()
    for number in range(1, count + 1):
        name = f'nico-local-dpf-host-{number}'
        machine = json.loads(subprocess.check_output([vm, 'inspect', name], text=True, timeout=120))
        key = machine.get('env', {}).get('VM_SSH_AUTHORIZED_KEY', '')
        fields = key.split()
        if len(fields) < 2 or fields[0] != 'ssh-ed25519' or '\n' in key.strip():
            raise ValueError(f'{name} has no valid public management key')
        blob = base64.b64decode(fields[1], validate=True)
        if len(blob) != 51 or blob[:19] != b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20':
            raise ValueError(f'{name} has an invalid Ed25519 public key')
        keys.add(' '.join(fields[:2]))
    if len(keys) != 1:
        raise ValueError('Tenant machines must share one stack management key')
    return keys.pop()


if __name__ == '__main__':
    print(management_key(int(os.environ['NICO_LOCAL_HOST_COUNT']), os.environ.get('VM_BIN', 'vm')))
