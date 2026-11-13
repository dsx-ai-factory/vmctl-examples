#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
repo_root=$(cd -- "$(dirname -- "$0")/../../../.." && pwd)
lab=$repo_root/library/nico/lab/build
bmc=$repo_root/library/bmc/bmc-mock
# The shared BMC image owns the application and its build inputs. The lab
# must not stage or rebuild a second copy in its Kubernetes control plane.
if rg -n 'nico-bmc-mock|bmc/bmc-mock' "$lab/Image.pkr.hcl" "$lab/provision.sh"; then
  echo 'Control-plane image still stages or builds the BMC application' >&2
  exit 1
fi
# Library main assembles the VM adapter with pinned, unpatched upstream BMC.
# Verify the shared build context is complete without requiring legacy patches.
for input in build.sh assemble.sh source.env Containerfile \
  ../adapter/Cargo.toml ../adapter/Cargo.lock.patch ../adapter/src/main.rs; do
  test -s "$bmc/$input" || {
    echo "Shared BMC build input is missing: $input" >&2
    exit 1
  }
done
echo 'BMC application build inputs belong only to the shared BMC image'
