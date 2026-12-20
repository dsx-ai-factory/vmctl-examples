#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Initialize the mixed profile's stopped BF4 from its pinned PLDM bundle."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

BMC = 'nico-local-dpf-dpu-bmc-1'
CONTROL = 'nico-local-dpf-nico'
SHIM = '/usr/local/libexec/vm-bmc-virsh'
PSID = 'MT_0000001875'
VERSION = '82.48.1628'
BUNDLE_SHA = 'c54af1ee7943f667d547af726fa4c25ba07fdefc46f0017e2715082e9c7996cb'
# Component range from the pinned BF4-DPU_0001_260614.10594610.0 PLDM header.
OFFSET, SIZE = 78776641, 10022400
DIGEST = 'd4d4844e8089471c1b0bf516eed914eb9b634d10bc839281188dfd0f22f17a69'
NIC = dict(version=VERSION, size=SIZE, sha256=DIGEST)
MANIFEST = dict(**NIC, psid=PSID, components=[dict(**NIC, name='nic', offset=0)])


def vm(*args):
    return subprocess.check_output([os.environ.get('VM_BIN', 'vm'), *args],
                                   text=True, timeout=360).strip()


def bridge(operation, *args):
    return json.loads(vm('shell', BMC, '--', 'sudo', SHIM, 'firmware-' + operation,
                         'power-target', *args))


def extract(bundle):
    if hashlib.sha256(bundle).hexdigest() != BUNDLE_SHA:
        raise ValueError('Unexpected BF4 firmware bundle SHA-256')
    payload = bundle[OFFSET:OFFSET + SIZE]
    if len(payload) != SIZE or hashlib.sha256(payload).hexdigest() != DIGEST:
        raise ValueError('Unexpected BF4 NIC component')
    return payload


def stage():
    # The artifact server is reachable from the control plane on the lab network.
    with tempfile.TemporaryDirectory() as tmp:
        package = Path(tmp) / 'bundle.fwpkg'
        remote = vm('shell', CONTROL, '--', 'mktemp')
        try:
            vm('shell', CONTROL, '--', 'curl', '-fsSL', '--retry', '3', '--max-time', '75',
               '--max-filesize', "88800065", '-o', remote, '--',
               os.environ['NICO_LOCAL_BF4_FW_BUNDLE'])
            vm('cp', f'{CONTROL}:{remote}', str(package))
        finally:
            vm('shell', CONTROL, '--', 'rm', '-f', '--', remote)
        payload = Path(tmp) / 'nic.bin'
        payload.write_bytes(extract(package.read_bytes()))
        manifest = Path(tmp) / 'manifest.json'
        manifest.write_text(json.dumps(MANIFEST))
        target = vm('shell', BMC, '--', 'mktemp', '-d')
        try:
            for path in (manifest, payload):
                vm('cp', str(path), f'{BMC}:{target}/{path.name}')
            return bridge('stage', target + '/manifest.json', target + '/nic.bin')
        finally:
            vm('shell', BMC, '--', 'rm', '-f', '--', target + '/manifest.json', target + '/nic.bin')
            vm('shell', BMC, '--', 'rmdir', '--', target)


def selection(state):
    if (state.get('schema') == 1 and state.get('psid') == PSID and not state.get('failure')
            and 'active' in state and 'pending' in state):
        for phase, active, pending in [('idle', None, None), ('pending', None, MANIFEST),
                                       ('active', MANIFEST, None)]:
            if (state.get('phase'), state['active'], state['pending']) == (phase, active, pending):
                return phase
    raise ValueError('Refusing unexpected BF4 board or firmware selection')


def prepare():
    phase = selection(bridge('state'))
    if phase == 'idle':
        phase = selection(stage())
        if phase != 'pending':
            raise ValueError('BF4 firmware staging did not produce the expected pending image')
    if phase == 'pending':
        if selection(bridge('activate', DIGEST)) != 'active':
            raise ValueError('BF4 firmware activation failed')
    if selection(bridge('state')) != 'active':
        raise ValueError('BF4 firmware selection did not persist')
    print(f'BF4 NIC firmware active: {PSID} {VERSION} sha256:{DIGEST}')


if __name__ == '__main__':
    prepare()
