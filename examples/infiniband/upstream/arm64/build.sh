#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
directory=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
[[ $(uname -s) == Linux && $(uname -m) == aarch64 ]] || {
    echo 'The pinned upstream image requires native Linux aarch64/KVM.' >&2
    exit 2
}
python3 "$directory/../../acceptance.py" --check-host
# Preparation is explicit; verify and stage helpers before vm hashes the context.
python3 "$directory/prepare.py" --offline
vm image layers infiniband/guest-arm64:latest > "$directory/build/inputs/base-image-layers.txt"
vm image build -t infiniband/upstream-arm64:latest "$directory/build"
