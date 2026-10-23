#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
fixture=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
images=${1:?usage: configure.sh source-built-test-images-directory}
baseline=v26.4.0
"$fixture/../scripts/check-host.sh"
bash "$fixture/install-registry.sh" "$images"
bash "$fixture/install-cluster-network.sh" "$baseline"
bash "$fixture/configure-api-forwarder.sh"
umask 077
kubeconfig=$(mktemp)
trap 'rm -f -- "$kubeconfig"' EXIT
vm shell dpf-stock-dpu-cp -- sudo cat /etc/kubernetes/admin.conf >"$kubeconfig"
vm cp "$kubeconfig" dpf-stock-management:/tmp/dpf-cluster-admin.conf
vm cp "$fixture/flavor.yaml" dpf-stock-management:/tmp/rshim-flavor.yaml
vm cp "$fixture/configure.py" dpf-stock-management:/tmp/rshim-configure.py
vm cp "$fixture/../../rshim/stock-bfb.json" dpf-stock-management:/tmp/stock-bfb.json
vm cp "$fixture/../../rshim/stock-bfb.py" dpf-stock-management:/tmp/stock-bfb.py
vm cp "$fixture/../../rshim/cloud-config.py" dpf-stock-management:/tmp/rshim-cloud-config.py
vm cp "$fixture/platform-config.py" dpf-stock-management:/tmp/rshim-platform-config.py
vm cp "$fixture/native-network.sh" dpf-stock-management:/tmp/rshim-native-network.sh
vm cp "$fixture/kubelet-network.sh" dpf-stock-management:/tmp/rshim-kubelet-network.sh
vm cp "$fixture/guest-log.py" dpf-stock-management:/tmp/rshim-guest-log.py
vm cp "$fixture/ovs-cni.py" dpf-stock-management:/tmp/rshim-ovs-cni.py
vm cp "$fixture/install-controller-trust.sh" dpf-stock-management:/tmp/rshim-install-controller-trust.sh
vm shell dpf-stock-management -- sudo bash -se -- "$baseline" <<'GUEST'
set -euo pipefail
umask 077
export KUBECONFIG=/etc/kubernetes/admin.conf
source /usr/share/dpf/versions.env
trap 'rm -f /tmp/dpf-cluster-admin.conf' EXIT
install -d -o 65532 -g 65532 -m 0775 /var/lib/dpf/bfb
kubectl -n dpf-operator-system create secret generic dpu-cluster-1-admin-kubeconfig \
    --from-file=super-admin.conf=/tmp/dpf-cluster-admin.conf --dry-run=client -o yaml | kubectl apply -f -
python3 /tmp/rshim-configure.py "/usr/share/dpf/source/doca-platform-${DPF_VERSION#v}" "$1"
kubectl apply --dry-run=server -f /var/lib/dpf/rshim-profile/prerequisites.yaml
kubectl apply -f /var/lib/dpf/rshim-profile/prerequisites.yaml
kubectl apply --dry-run=server -f /var/lib/dpf/rshim-profile/flavor.yaml
kubectl apply -f /var/lib/dpf/rshim-profile/bfb.yaml
kubectl -n dpf-operator-system wait --for=jsonpath='{.status.phase}'=Ready bfb/bf-bundle --timeout=20m
# Check the bytes downloaded by the real controller before creating any DPU.
bfb_file=$(kubectl -n dpf-operator-system get bfb/bf-bundle -o jsonpath='{.status.fileName}')
[[ $bfb_file =~ ^[A-Za-z0-9_.-]+\.bfb$ ]] || { echo 'Invalid BFB status filename' >&2; exit 1; }
python3 /tmp/stock-bfb.py --verify "/var/lib/dpf/bfb/$bfb_file"
bash /tmp/rshim-install-controller-trust.sh
# Fail before provisioning if the actual controller cannot read the chart.
kubectl apply -f /var/lib/dpf/rshim-profile/registry-probe.yaml
kubectl -n dpf-operator-system wait dpuservicetemplate/rshim-registry-probe --for=condition=Ready --timeout=180s
kubectl delete -f /var/lib/dpf/rshim-profile/registry-probe.yaml --wait=true --timeout=60s
python3 - <<'PY'
import importlib.util, json, subprocess
spec = importlib.util.spec_from_file_location('platform_config', '/tmp/rshim-platform-config.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
def read_nodes():
    return json.loads(subprocess.check_output([
        'kubectl', '--request-timeout=30s', '-n', 'dpf-operator-system',
        'get', 'dpunodes', '-o', 'json',
    ], timeout=35))
module.wait_for_reboot_configuration(read_nodes)
print('Both DPU nodes use verified external reboot configuration.')
PY
kubectl get nodes -L feature.node.kubernetes.io/dpu-enabled
GUEST
