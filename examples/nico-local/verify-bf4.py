#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Check actual BF4 service-chain state and established underlay routes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from bf4_reconcile import DTS, OWNER, UPLINK_MTU, uplinks

HERE = Path(__file__).resolve().parent
VM = os.environ.get('VM_BIN', 'vm')


def ready(obj):
    return any(c['type'] == 'Ready' and c['status'] == 'True'
               and c.get('observedGeneration') == obj['metadata']['generation']
               for c in obj.get('status', {}).get('conditions', []))


def established(summary):
    for key in ('dpu1', 'dpu1b'):
        peer = summary.get('peers', {}).get(key, {})
        if (peer.get('state') != 'Established' or peer.get('pfxRcd', 0) < 1
                or peer.get('pfxSnt', 0) < 1 or peer.get('peerUptimeMsec', 0) < 60000):
            return False
    return True


def check():
    namespace = os.environ.get('NICO_LOCAL_DPF_NAMESPACE', 'dpf-operator-system')
    objects = json.loads(subprocess.check_output([
        str(HERE / 'guest-kubectl.sh'), '-n', namespace, 'get', OWNER, DTS, '-o', 'json'
    ], timeout=30))['items']
    if len(objects) != 2 or not all(map(ready, objects)):
        return 'waiting for the BF4 deployment and telemetry template'
    deployment = next(o for o in objects if o['kind'] == 'DPUDeployment')
    switches = deployment['spec']['serviceChains']['switches']
    if any(switches[i].get('serviceMTU') != UPLINK_MTU for i in uplinks(switches).values()):
        return 'waiting for BF4 uplink MTUs'
    summary = json.loads(subprocess.check_output([
        VM, 'shell', 'nico-local-dpf-tor', '--', 'sudo', 'vtysh', '-c',
        'show bgp ipv4 unicast summary json'
    ], timeout=30))
    if not established(summary):
        return 'waiting for both BF4 BGP sessions to exchange routes and stay up for 60 seconds'


def main():
    deadline = time.monotonic() + int(os.environ.get('NICO_LOCAL_DPF_WAIT_SECONDS', '2700'))
    while True:
        try:
            reason = check()
        except (subprocess.SubprocessError, json.JSONDecodeError) as exc:
            reason = str(exc)
        if not reason:
            print('BF4 deployment and telemetry ready, both BGP peers stable')
            return
        if time.monotonic() >= deadline:
            sys.exit('BF4 readiness timed out: ' + reason)
        print(reason, flush=True)
        time.sleep(10)


if __name__ == '__main__':
    main()
