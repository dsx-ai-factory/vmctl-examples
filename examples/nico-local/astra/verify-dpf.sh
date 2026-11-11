#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
astra=$(cd -- "$(dirname -- "$0")" && pwd)
export NICO_LOCAL_HOST_COUNT=2 NICO_LOCAL_NVLINK=true
export NICO_LOCAL_PORT_OFFSET=${NICO_LOCAL_PORT_OFFSET:-10000}
export NICO_LOCAL_STACK_FILE="$astra/vm.yaml"
# DPF 26.8 installs CNI through its native installer DaemonSet. The generic
# example's legacy ovs-cni image is not deployed in this release.
export NICO_LOCAL_OVS_CNI_IMAGE
NICO_LOCAL_OVS_CNI_IMAGE=$(python3 -c 'import json,sys; s=json.load(open(sys.argv[1])); print("nvcr.io/nvidia/doca/dpf-cni-installer:"+s["dpf_version"])' "$astra/controller/source.json")
exec bash "$astra/../verify-dpf.sh"
