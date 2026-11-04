#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
directory=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || {
    echo 'The pinned NICo discovery image requires native Linux x86_64/KVM.' >&2
    exit 2
}
python3 "$directory/../../acceptance.py" --check-host
python3 "$directory/prepare.py" --offline
vm image layers infiniband/upstream-amd64:latest > "$directory/build/inputs/nico-base-image-layers.txt"
vm image build -t infiniband/nico-discovery-amd64:latest "$directory/build"
