#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
fixture=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
vm cp "$fixture/api-certificate.py" dpf-stock-dpu-cp:/tmp/rshim-api-certificate.py
vm shell dpf-stock-dpu-cp -- sudo bash -se <<'GUEST'
set -euo pipefail
umask 077
trap 'rm -f /tmp/rshim-api-certificate.py' EXIT
python3 /tmp/rshim-api-certificate.py
GUEST
vm cp "$fixture/api-forwarder.yaml" dpf-stock-management:/tmp/rshim-api-forwarder.yaml
vm shell dpf-stock-management -- sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf apply -f /tmp/rshim-api-forwarder.yaml
vm shell dpf-stock-management -- sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf -n dpf-operator-system rollout status deployment/rshim-dpu-api-forwarder --timeout=180s
