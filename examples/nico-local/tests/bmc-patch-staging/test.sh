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
# Library now assembles an MIT adapter against unpatched upstream sources.
# Its lockfile patch and adapter sources remain shared-image build inputs.
grep -Fq '"$script_dir/assemble.sh" "$work_dir"' "$bmc/build.sh"
grep -Fq 'sha256sum --check' "$bmc/assemble.sh"
for input in Cargo.toml Cargo.lock.patch src/main.rs src/redfish.rs; do
  test -s "$bmc/../adapter/$input"
done
grep -Fq '"$adapter_dir/Cargo.lock.patch"' "$bmc/assemble.sh"
echo 'BMC application build inputs belong only to the shared BMC image'
