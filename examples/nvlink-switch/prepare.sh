#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Builds the lab's own images on top of the library images it uses:
#
#   nvlink-switch/control-plane  NICo with RMS, from library/nico-images-arm64
#   nvlink-switch/switch-bmc     the switch tray BMC, from library/bmc-arm64
#
# The lab also runs library/nvswitch-arm64 directly. Library images are built
# from vmctl-library; image builds reuse their cache when inputs match.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
VM_BIN=${VM_BIN:-vm}

case "$(uname -m)" in
  aarch64|arm64) ;;
  *) echo "the NVLink switch lab builds and runs on native arm64 hosts" >&2; exit 2 ;;
esac

images=$("$VM_BIN" image ls)
for parent in library/nico-images-arm64:latest library/bmc-arm64:latest library/nvswitch-arm64:latest; do
  if ! awk -v image="$parent" '$2 == image && $NF == "yes" { found = 1 } END { exit !found }' <<<"$images"; then
    printf 'required library image is missing\n  image: %s\n  hint: build it from vmctl-library first\n' "$parent" >&2
    exit 1
  fi
done

build() {
  PKR_VAR_vm_accelerator=kvm PKR_VAR_vm_cpu_model=host \
    "$VM_BIN" image build -t "$1" "$(realpath "$2")"
}
build nvlink-switch/switch-bmc:latest "$example_dir/switch-bmc/build"
build nvlink-switch/control-plane:latest "$example_dir/control-plane/build"
