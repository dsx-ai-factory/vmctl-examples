#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
fixture=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
[[ $(uname -s) == Linux ]] || {
    echo 'The InfiniBand guest image requires a Linux/KVM host.' >&2
    exit 2
}
case $(uname -m) in
    x86_64) architecture=amd64; context=$fixture/guest/build ;;
    aarch64|arm64) architecture=arm64; context=$fixture/guest/arm64/build ;;
    *) echo 'InfiniBand fixtures support amd64 and arm64 hosts.' >&2; exit 2 ;;
esac
[[ -r /dev/kvm && -w /dev/kvm ]] || {
    echo 'KVM must be available to build the InfiniBand guest image.' >&2
    exit 2
}
python3 "$fixture/acceptance.py" --check-host
# vm image build receives a self-contained context, including this exact source.
install -d "$context/inputs"
install -m 0644 "$fixture/guest/conformance.c" "$context/inputs/conformance.c"
vm image build -t "infiniband/guest-$architecture:latest" "$context"
