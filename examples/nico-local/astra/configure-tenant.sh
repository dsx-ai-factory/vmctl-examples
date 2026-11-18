#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
astra=$(cd -- "$(dirname -- "$0")" && pwd)
export NICO_LOCAL_HOST_COUNT=2 NICO_LOCAL_NVLINK=true
export NICO_LOCAL_PORT_OFFSET=${NICO_LOCAL_PORT_OFFSET:-10000}
export NICO_LOCAL_STACK_FILE="$astra/vm.yaml"
export NICO_LOCAL_SPECTRUM_X_PARTITION_NAME=nico-local-astra
export NICO_LOCAL_SPECTRUM_X_DEVICE='NVIDIA Dual ConnectX-9 SuperNIC C9280V for Vera Rubin NVL 144 systems, Crypto Enabled, Secure Boot Enabled, Liquid Cooled'
export NICO_LOCAL_SPECTRUM_X_COUNT=8
exec bash "$astra/../configure-tenant.sh"
