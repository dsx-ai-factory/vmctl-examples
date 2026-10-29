#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Caller owns stack startup, artifact collection and unconditional cleanup.
set -euo pipefail
fixture=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd -- "$fixture/../.." && pwd)
scripts="$repo/examples/dpf/scripts"
# stack up has already checked the initial image's readiness. Its NoCloud
# drive must be absent when the BFB's own DPF cloud-init seed first boots:
# cloud-init otherwise merges the drive last and replaces DPF's user-data.
# Inspect both targets before changing either. A missing configuration drive
# means preparation already happened: do not stop that installed/prepared DPU.
# A stopped target can be left by a failed start after a successful detach.
python3 - <<'PY'
import json
import subprocess

targets = []
for number in (1, 2):
    name = f'dpf-stock-dpu-{number}'
    machine = json.loads(subprocess.check_output(['vm', 'inspect', name], text=True))
    if not isinstance(machine, dict) or machine.get('name') != name:
        raise RuntimeError(f'{name}: inspection did not identify the expected target')
    state = machine.get('state')
    seed = machine.get('config_drive_path', '')
    runtime = machine.get('runtime')
    if not isinstance(seed, str) or state not in ('running', 'stopped'):
        raise RuntimeError(f'{name}: invalid configuration drive or lifecycle state')
    if (state == 'stopped' and runtime is not None or
            state == 'running' and (not isinstance(runtime, dict) or runtime.get('phase') != 'running')):
        raise RuntimeError(f'{name}: runtime is transitioning; retry after it settles')
    targets.append((name, state, bool(seed)))

for name, state, seeded in targets:
    if seeded:
        # Only the disposable seed still has this drive. It does not reliably
        # handle the virtual power button; installed-DPU reboots stay graceful.
        if state == 'running':
            subprocess.run(['vm', 'kill', name], check=True)
        subprocess.run(['vm', 'machine', 'detach-config-drive', name], check=True)
    if seeded or state == 'stopped':
        subprocess.run(['vm', 'start', name], check=True)
PY
for tuple in 'management 10 0a' 'dpu-cp 11 0b' 'host-1 31 1f' 'host-2 32 20'; do
    read -r name address suffix <<<"$tuple"
    vm cp "$scripts/configure-admin.sh" "dpf-stock-$name:/tmp/dpf-configure-admin.sh"
    vm shell "dpf-stock-$name" -- sudo bash /tmp/dpf-configure-admin.sh "192.168.50.$address/24" "02:dd:50:00:00:$suffix"
    vm cp "$scripts/bootstrap-node.sh" "dpf-stock-$name:/tmp/dpf-bootstrap-node.sh"
    if [[ $name == host-* ]]; then
        vm cp "$fixture/host-bridge.py" "dpf-stock-$name:/tmp/host-bridge.py"
        vm cp "$fixture/configure-host-bridge.sh" "dpf-stock-$name:/tmp/rshim-configure-host-bridge.sh"
        vm shell "dpf-stock-$name" -- sudo bash /tmp/rshim-configure-host-bridge.sh
    fi
done
vm shell dpf-stock-management -- sudo bash /tmp/dpf-bootstrap-node.sh management 192.168.50.10 management
vm shell dpf-stock-dpu-cp -- sudo bash /tmp/dpf-bootstrap-node.sh control-plane 192.168.50.11 dpu-control-plane
umask 077
join_file=$(mktemp)
trap 'rm -f -- "$join_file"' EXIT
vm shell dpf-stock-management -- sudo kubeadm token create --print-join-command >"$join_file"
for n in 1 2; do
    vm shell "dpf-stock-host-$n" -- sudo bash /tmp/dpf-bootstrap-node.sh host "192.168.50.$((30+n))" "worker$n"
    vm cp "$join_file" "dpf-stock-host-$n:/tmp/dpf-join.sh"
    vm shell "dpf-stock-host-$n" -- sudo bash -c 'if ! test -f /etc/kubernetes/kubelet.conf; then bash /tmp/dpf-join.sh; fi; rm -f /tmp/dpf-join.sh'
done
# HostAgent reads this label when its pod is first created. Setting it only
# inside the upstream suite is too late once configure has started discovery.
vm shell dpf-stock-management -- sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf label nodes worker1 worker2 \
    node-role.kubernetes.io/worker= \
    provisioning.dpu.nvidia.com/reboot-method=external \
    provisioning.dpu.nvidia.com/dpu-reboot-after-install= --overwrite
vm cp "$scripts/install-operator.sh" dpf-stock-management:/tmp/dpf-install-operator.sh
vm cp "$fixture/install-discovery.sh" dpf-stock-management:/tmp/rshim-install-discovery.sh
vm shell dpf-stock-management -- sudo bash /tmp/dpf-install-operator.sh
vm shell dpf-stock-management -- sudo bash /tmp/rshim-install-discovery.sh
vm cp "$repo/examples/dpf/test-configs/logging/loki-values.yaml" dpf-stock-management:/tmp/rshim-loki-values.yaml
vm cp "$repo/examples/dpf/test-configs/logging/otel-values.yaml" dpf-stock-management:/tmp/rshim-otel-values.yaml
vm cp "$fixture/install-monitoring.sh" dpf-stock-management:/tmp/rshim-install-monitoring.sh
vm cp "$fixture/host-cni.py" dpf-stock-management:/tmp/rshim-host-cni.py
vm shell dpf-stock-management -- sudo bash /tmp/rshim-install-monitoring.sh
