#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Observe stock-BFB readiness from the host without leaving a guest poll running."""
import json
import signal
import subprocess
import sys
import time

from dpf_poll import PendingObservation, detail, retry_read


def read_dpus():
    result = subprocess.run([
        'vm', 'shell', 'dpf-stock-management', '--', 'sudo', 'kubectl',
        '--kubeconfig=/etc/kubernetes/admin.conf', '--request-timeout=20s',
        '-n', 'dpf-operator-system', 'get', 'dpus', '-o', 'json',
    ], check=True, capture_output=True, text=True, timeout=30)
    items = json.loads(result.stdout)['items']
    if not isinstance(items, list):
        raise ValueError('DPF API returned a non-list DPU collection')
    return items


def wait_ready(read=read_dpus, timeout=2700, interval=15, report=print):
    def observe():
        owned = [dpu for dpu in read()
                 if any(owner.get('kind') == 'DPUSet' and owner.get('name') == 'stock-bfb'
                        for owner in (dpu.get('metadata') or {}).get('ownerReferences', []))]
        phases = {(dpu.get('metadata') or {}).get('name', '<pending>'):
                  (dpu.get('status') or {}).get('phase') for dpu in owned}
        report(phases)
        if 'Error' in phases.values():
            raise RuntimeError('DPF reported a provisioning error; inspect DPU conditions')
        if len(owned) != 2 or any(phase != 'Ready' for phase in phases.values()):
            raise PendingObservation(f'both stock-BFB DPUs are not Ready: {phases}')
        return owned

    return retry_read(observe, deadline=time.monotonic() + timeout,
                      description='DPF provisioning readiness', interval=interval)


def main():
    # Raising during subprocess.run makes it terminate/reap its local vm child.
    # Every guest command is one bounded read, with no remote polling process.
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(128 + signum))
    wait_ready(report=lambda phases: print(phases, flush=True))


if __name__ == '__main__':
    try:
        main()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, TimeoutError,
            ValueError, RuntimeError) as error:
        sys.exit('DPF provisioning wait failed: ' + detail(error))
