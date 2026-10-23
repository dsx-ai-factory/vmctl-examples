#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
profile=$(cd -- "$(dirname -- "$0")" && pwd)
"$profile/../scripts/check-host.sh"
umask 077
artifacts=${1:?usage: provision.sh REBOOT_EVIDENCE_DIRECTORY}
mkdir -p "$artifacts"
vm cp "$profile/dpuset.yaml" dpf-stock-management:/tmp/stock-dpuset.yaml
python3 -u "$profile/external-reboot.py" "$artifacts" >"$artifacts/watcher.log" 2>&1 &
watcher=$!
provisioner=
cleanup() {
    for pid in "$watcher" "$provisioner"; do
        [[ -n $pid ]] || continue
        if kill -0 "$pid" 2>/dev/null; then kill -TERM "$pid"; fi
        if wait "$pid"; then :; else
            status=$?
            case "$status" in 143|127) ;; *) printf 'Provisioning helper failed: %s\n' "$status" >&2 ;; esac
        fi
    done
}
trap cleanup EXIT
vm shell dpf-stock-management -- sudo bash -se <<'GUEST' &
set -euo pipefail
export KUBECONFIG=/etc/kubernetes/admin.conf
profile=/var/lib/dpf/rshim-profile
kubectl apply -f "$profile/cluster.yaml" -f "$profile/bfb.yaml" -f "$profile/flavor.yaml"
kubectl -n dpf-operator-system label dpucluster dpu-cluster-1 dpf.vmctl.io/pool=stock-bfb --overwrite
kubectl -n dpf-operator-system label dpunode worker1 worker2 dpf.vmctl.io/pool=stock-bfb --overwrite
kubectl apply -f /tmp/stock-dpuset.yaml
python3 - <<'PY'
import json, subprocess, time
deadline = time.monotonic() + 2700
while time.monotonic() < deadline:
    result = subprocess.check_output(['kubectl', '--request-timeout=20s', '-n',
        'dpf-operator-system', 'get', 'dpus', '-o', 'json'], timeout=30)
    items = json.loads(result)['items']
    owned = [d for d in items if any(o.get('kind') == 'DPUSet' and o.get('name') == 'stock-bfb'
                                   for o in d['metadata'].get('ownerReferences', []))]
    print({d['metadata']['name']: d.get('status', {}).get('phase') for d in owned}, flush=True)
    if any(d.get('status', {}).get('phase') == 'Error' for d in owned):
        raise RuntimeError('DPF reported a provisioning error; inspect DPU conditions')
    if len(owned) == 2 and all(d.get('status', {}).get('phase') == 'Ready' for d in owned):
        break
    time.sleep(15)
else:
    raise TimeoutError('DPF did not report both stock-BFB DPUs Ready within 45 minutes')
PY
GUEST
provisioner=$!
if wait -n -p completed "$watcher" "$provisioner"; then status=0; else status=$?; fi
if [[ ${completed:-} == "$watcher" ]]; then
    watcher=
    cat "$artifacts/watcher.log" >&2
    echo 'External reboot handler ended before provisioning completed.' >&2
    exit 1
fi
provisioner=
[[ $status == 0 ]] || exit "$status"
bash "$profile/validate-installed.sh"
