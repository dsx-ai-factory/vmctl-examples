#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
install -d -m 0755 /opt/nico-astra/dpf/deploy/charts
python3 - <<'PY'
import hashlib, json
from pathlib import Path
p = Path('/tmp/astra-inputs')
pin = json.loads((p / 'source.json').read_text())
if hashlib.sha256((p / 'dpf-operator.tgz').read_bytes()).hexdigest() != pin['dpf_chart_sha256']:
    raise SystemExit('Official DPF chart checksum mismatch')
PY
tar -xzf /tmp/astra-inputs/dpf-operator.tgz -C /opt/nico-astra/dpf/deploy/charts
export NICO_DPF_SRC=/opt/nico-astra/dpf
export NICO_DPF_IMAGE_REPO=nvcr.io/nvidia/doca/dpf-system
export NICO_DPF_IMAGE_TAG=v26.8.0
# setup.sh renders this operator configuration template with its API endpoint.
install -m 0644 /tmp/astra-inputs/dpfoperatorconfig.yaml.tmpl \
  /opt/nico/helm-prereqs/operators/dpf/dpfoperatorconfig.yaml.tmpl
bash /tmp/astra-inputs/provision-library.sh
install -D -m 0644 /tmp/astra-inputs/source.json /usr/share/nico-astra/source.json
rm -rf /tmp/astra-inputs
