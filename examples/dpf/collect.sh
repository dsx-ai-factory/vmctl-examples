#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Collect before stack down, including when upstream setup or a test fails.
set -euo pipefail
artifacts=${1:?usage: collect.sh artifacts-directory}
umask 077
mkdir -p "$artifacts"
status=0
for name in management dpu-cp host-1 host-2 dpu-1 dpu-2; do
    machine="dpf-stock-$name"
    if vm inspect "$machine" >"$artifacts/$name-machine.json"; then
        if ! python3 - "$artifacts/$name-machine.json" "$artifacts/$name-native.log" <<'PY'
import json, pathlib, shutil, sys
machine = json.loads(pathlib.Path(sys.argv[1]).read_text())
runtime = machine.get('runtime')
if runtime:
    shutil.copyfile(runtime['log_path'], sys.argv[2])
PY
        then echo "Could not collect $machine native diagnostics." >&2; status=1; fi
    else status=1
    fi
    if ! vm logs "$machine" >"$artifacts/$name-serial.log" 2>&1; then
        echo "Could not collect $machine live serial log (it may be stopped)." >&2
    fi
done
if ! vm shell dpf-stock-management -- sudo bash -se >"$artifacts/cluster-state.log" 2>&1 <<'GUEST'
set -euo pipefail
export KUBECONFIG=/etc/kubernetes/admin.conf
kubectl --request-timeout=30s get nodes -o wide
kubectl --request-timeout=30s get pods -A -o wide
kubectl --request-timeout=30s -n dpf-operator-system get dpu,dpunode,dpudevice,dpucluster,bfb,dpuset,dpudeployment,dpfoperatorconfig -o yaml
kubectl --request-timeout=30s get events -A --sort-by=.lastTimestamp
GUEST
then echo 'Could not collect complete management-cluster state.' >&2; status=1; fi
if ! vm shell dpf-stock-dpu-cp -- sudo bash -se >"$artifacts/dpu-cluster-state.log" 2>&1 <<'GUEST'
set -euo pipefail
export KUBECONFIG=/etc/kubernetes/admin.conf
kubectl --request-timeout=30s get nodes -o wide
kubectl --request-timeout=30s get pods -A -o wide
kubectl --request-timeout=30s get events -A --sort-by=.lastTimestamp
GUEST
then echo 'Could not collect complete DPU-cluster state.' >&2; status=1; fi
for n in 1 2; do
    if ! vm shell dpf-stock-management -- sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf \
        --request-timeout=30s -n dpf-operator-system logs "worker$n-dms" --all-containers --prefix \
        >"$artifacts/worker$n-dms.log" 2>&1; then
        echo "Could not collect worker$n DMS/HostAgent logs." >&2; status=1
    fi
done
if ! vm shell dpf-stock-management -- sudo bash -se >"$artifacts/bfb-registry.log" 2>&1 <<'GUEST'
set -euo pipefail
export KUBECONFIG=/etc/kubernetes/admin.conf
selector=dpu.nvidia.com/component=bfb-registry
kubectl --request-timeout=30s -n dpf-operator-system get pods -l "$selector" -o yaml
names=$(kubectl --request-timeout=30s -n dpf-operator-system get pods -l "$selector" -o name)
for pod in $names; do
    kubectl --request-timeout=30s -n dpf-operator-system logs "$pod" --all-containers --prefix
    # A previous container may not exist. Keep that diagnostic without
    # preventing collection of the remaining current/previous logs.
    if ! kubectl --request-timeout=30s -n dpf-operator-system logs "$pod" --all-containers --prefix --previous; then
        echo "No previous container logs available for $pod." >&2
    fi
done
GUEST
then echo 'Could not collect complete BFB registry diagnostics.' >&2; status=1; fi
reports=$(mktemp "$artifacts/.reports.XXXXXX")
trap 'rm -f -- "$reports"' EXIT
if vm shell dpf-stock-management -- sudo bash -se >"$reports" <<'GUEST'
set -euo pipefail
# A DPUSet-only provisioning run does not create upstream Ginkgo reports.
if [[ -d /var/lib/dpf/reports ]]; then
    tar -czf - -C /var/lib/dpf reports
else
    echo 'No upstream test reports were produced by this run.' >&2
fi
GUEST
then
    if [[ ! -s $reports ]]; then
        rm -f -- "$artifacts/reports.tgz"
    elif tar -tzf "$reports" >/dev/null; then
        mv -- "$reports" "$artifacts/reports.tgz"
    else
        echo 'Could not collect upstream test reports: invalid archive.' >&2; status=1
    fi
else
    echo 'Could not collect upstream test reports.' >&2; status=1
fi
exit "$status"
