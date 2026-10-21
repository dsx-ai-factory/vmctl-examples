#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
example=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(cd -- "$example/../.." && pwd)
"$example/scripts/check-host.sh"
cd "$repo"
source library/nico/source.env
export PKR_VAR_vm_accelerator=kvm PKR_VAR_vm_cpu_model=host
vm build -t library/ubuntu-26.04-arm64:latest "$repo/library/roots/ubuntu-26.04-arm64/build"
vm build -t library/ubuntu-24.04-arm64:latest "$repo/library/roots/ubuntu-24.04-arm64/build"
mkdir -p "$example/images/node/inputs"
cp "$example/versions.env" "$example/images/node/inputs/versions.env"
for role in infrastructure management control-plane host probe; do
  vm build --arg "dpf_role=$role" -t "dpf/$role:latest" "$example/images/node"
done
library/bmc/build-inputs.sh arm64
vm build -t library/bmc-arm64:latest "$repo/library/bmc/arm64/build"
vm build --arg nico_bmc_arch=aarch64 -t dpf/bmc:latest "$example/images/bmc"
library/dpu/build-inputs.sh
vm build -t library/dpu:latest "$repo/library/dpu/build"
vm build -t dpf/dpu-os:latest "$example/images/dpu"
bash devices/mlx5/cmd/mlx5-device-uefi/build-rom.sh
vm devices build "$repo/devices/mlx5/cmd/mlx5-direct"
vm devices build "$repo/devices/power_reset_controller"
printf 'All DPF topology images and devices built.\n'
