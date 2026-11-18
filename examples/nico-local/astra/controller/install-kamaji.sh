#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
# Upgrade the inherited prerequisite to the official DPF release's version.
set -euo pipefail
export KUBECONFIG=/var/snap/microk8s/current/credentials/client.config
inputs=/tmp/astra-build
python3 - <<'CHECK'
import hashlib,json
from pathlib import Path
root=Path('/tmp/astra-build')
pin=json.loads((root/'source.json').read_text())
for name,key in [(f"kamaji-{pin['kamaji_version']}.tgz",'kamaji_chart_sha256'),
                 ('kamaji-values.yaml','kamaji_values_sha256')]:
    if hashlib.sha256((root/name).read_bytes()).hexdigest()!=pin[key]:
        raise SystemExit('Kamaji checksum mismatch: '+name)
CHECK
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
chart="$inputs/kamaji-1.4.0.tgz"
# A restored cluster can report Ready before kube-proxy routes webhook
# services correctly. Exercise admission through the API without changing data.
wait_admission() {
  local namespace=$1 resource=$2 name=$3 deadline=$((SECONDS + 600))
  while true; do
    if /snap/bin/microk8s kubectl get "$resource" "$name" -n "$namespace" -o json >"$work/probe.json" &&
       /snap/bin/microk8s kubectl replace --dry-run=server -f "$work/probe.json" >/dev/null; then
      return 0
    fi
    (( SECONDS < deadline )) || { echo "Webhook readiness timed out: $resource/$name" >&2; return 1; }
    sleep 5
  done
}
wait_admission dpf-operator-system certificates.cert-manager.io kamaji-serving-cert
wait_admission dpf-operator-system issuers.cert-manager.io kamaji-selfsigned-issuer
wait_admission dpf-operator-system datastores.kamaji.clastix.io default
# Helm show crds concatenates these chart files without YAML document
# separators, causing kubectl to see only the last resource. Apply each file.
for resource in datastores kubeconfiggenerators tenantcontrolplanes; do
  tar -xOzf "$chart" "kamaji/crds/kamaji.clastix.io_${resource}.yaml" > "$work/$resource.yaml"
  test -s "$work/$resource.yaml"
  /snap/bin/microk8s kubectl apply --server-side --force-conflicts -f "$work/$resource.yaml"
done
/snap/bin/microk8s helm3 upgrade --install kamaji "$chart" \
  --namespace dpf-operator-system --reset-values \
  -f "$inputs/kamaji-values.yaml" --set replicaCount=2 --wait --timeout=10m
