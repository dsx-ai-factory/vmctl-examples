#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Builds the lab's images: the switch tray (library/nvswitch-arm64, from the
# pinned vmctl-library) and the compute trays' OS (nvlink-gpu/compute, Ubuntu
# with the simulated GPUs' guest stack). Image builds reuse their cache when
# inputs match.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
library=$(cd -- "$example_dir/../../deps/vmctl-library" && pwd)
VM_BIN=${VM_BIN:-vm}

case "$(uname -m)" in
  aarch64|arm64) ;;
  *) echo "the NVLink GPU lab builds and runs on native arm64 hosts" >&2; exit 2 ;;
esac
[[ -f $library/devices/nvidia_gpu/guest/install.sh ]] || {
  printf 'the pinned vmctl-library is missing\n  expected path: %s\n  hint: git submodule update --init deps/vmctl-library\n' \
    "$library/devices/nvidia_gpu/guest/install.sh" >&2
  exit 1
}

images=$("$VM_BIN" image ls)
if ! awk '$2 == "library/ubuntu-26.04-arm64:latest" && $NF == "yes" { found = 1 } END { exit !found }' <<<"$images"; then
  printf 'required library image is missing\n  image: library/ubuntu-26.04-arm64:latest\n  hint: build it from vmctl-library first\n' >&2
  exit 1
fi

"$library/library/nvswitch/arm64/build-inputs.sh"
PKR_VAR_vm_accelerator=kvm PKR_VAR_vm_cpu_model=host \
  "$VM_BIN" image build -t library/nvswitch-arm64:latest --arg nvswitch_cpu_model=host \
    "$library/library/nvswitch/arm64/build"

# The compute recipe installs the GPU device's guest side; stage the device
# inside the build directory so the image cache tracks it.
inputs=$example_dir/compute/build/inputs
rm -rf -- "$inputs"
install -d -m 0755 "$inputs"
cp -R "$library/devices/nvidia_gpu" "$inputs/nvidia-gpu"
"$VM_BIN" image build -t nvlink-gpu/compute:latest "$example_dir/compute/build"
