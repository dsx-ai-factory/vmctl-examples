#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
# This development stack deliberately builds the sibling Library checkout,
# including its unmerged mlx5 model changes. vm.yaml names the same source.
library=$(cd -- "$here/../../../vmctl-library" && pwd)
bash "$library/devices/mlx5/cmd/mlx5-device-uefi/build-rom.sh"
vm image build -t library/mlx5-doca:latest "$library/library/mlx5-doca/build"
vm image build -t library/mlx5-doca-benchmark:latest "$library/library/mlx5-doca/benchmark/build"
vm image build -t mlx5-doca/endpoint:latest "$here/endpoint/build"
