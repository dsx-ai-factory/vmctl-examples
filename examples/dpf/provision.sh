#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
profile=$(cd -- "$(dirname -- "$0")" && pwd)
"$profile/scripts/check-host.sh"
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
trap 'exit 143' TERM
trap 'exit 130' INT
(
vm shell dpf-stock-management -- sudo bash -se <<'GUEST'
set -euo pipefail
export KUBECONFIG=/etc/kubernetes/admin.conf
profile=/var/lib/dpf/rshim-profile
kubectl --request-timeout=30s apply -f "$profile/cluster.yaml" -f "$profile/bfb.yaml" -f "$profile/flavor.yaml"
kubectl --request-timeout=30s -n dpf-operator-system label dpucluster dpu-cluster-1 dpf.vmctl.io/pool=stock-bfb --overwrite
kubectl --request-timeout=30s -n dpf-operator-system label dpunode worker1 worker2 dpf.vmctl.io/pool=stock-bfb --overwrite
kubectl --request-timeout=30s apply -f /tmp/stock-dpuset.yaml
GUEST
exec python3 -u "$profile/wait-ready.py"
) &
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
