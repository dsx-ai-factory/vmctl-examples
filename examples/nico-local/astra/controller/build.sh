#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
[[ $# == 1 && -d $1 ]] || { echo 'usage: controller/build.sh BF4_MEDIA_DIRECTORY (inside the composed workspace)' >&2; exit 2; }
here=$(cd -- "$(dirname -- "$0")" && pwd)
workspace=$(cd -- "$here/../../../.." && pwd)
[[ -f $workspace/library/nico/images-arm64/build/Image.pkr.hcl ]] || {
  echo 'Run inside the composed source workspace' >&2; exit 2;
}
media=$(realpath -- "$1")
output=$here/../output/controller
namespace=nvcr.io/0494871591892252/devtech-core
python3 "$here/stage.py" --workspace "$workspace" --output "$output"
# Managed parent is explicit. Normal vm cache lookup decides whether it needs
# rebuilding; source compilation stays inside the image recipes.
vm image build -t library/nico-deps-arm64:latest "$workspace/library/nico/deps-arm64/build"
vm image build -t "$namespace/nico-astra-images:local" "$output/images/build"
vm image build -t "$namespace/nico-astra-control-plane:local" "$output/control-plane/build"
vm image build --arg nico_host_arch=aarch64 -t "$namespace/nico-astra-host-os:local" \
  "$output/host-os/build"
# This generic layer's BF3 image is an explicit compatibility input. ASTRA
# hosts select the BF4 ISO in media.json, not this image.
NICO_VERSION=5bd234db9575ebb88bcc0b12a37c1c7c1e072575 \
  bash "$workspace/library/dpu/build-inputs.sh"
vm image build -t library/ubuntu-24.04-arm64:latest "$workspace/library/roots/ubuntu-24.04-arm64/build"
vm image build -t library/dpu:latest "$workspace/library/dpu/build"
python3 "$workspace/examples/nico-local/stage-build-inputs.py" "$workspace/examples/nico-local/dpu/build"
vm image build -t nico-local-dpf/dpu-os "$workspace/examples/nico-local/dpu/build"
vm image export --flatten nico-local-dpf/dpu-os --output "$output/dpu-image.vmi"
vm image export --flatten "$namespace/nico-astra-host-os:local" --output "$output/host-image.vmi"
mkdir -p "$output/cni"
if [[ ! -e $output/cni/cni-image.id ]]; then
  bash "$workspace/library/nico/lab/build/cni-image/export-stock.sh" "$output/cni"
fi
python3 "$here/prepare-lab.py" --workspace "$workspace" --output "$output" \
  --media "$media" --host-image "$output/host-image.vmi" \
  --dpu-image "$output/dpu-image.vmi" --cni "$output/cni"
vm image build --arg nico_build_memory_mib=32768 --arg nico_build_cpus=16 \
  -t "$namespace/nico-astra-lab:local" "$output/lab/build"
vm image build --from "$namespace/nico-astra-lab:local" \
  --arg nico_rms_switch_dns_domain=nvswitch.nico-local.test \
  -t "$namespace/nico-astra-rms:local" "$output/rms/build"
vm image build -t "$namespace/nico-astra-controller:local" "$output/final/build"
