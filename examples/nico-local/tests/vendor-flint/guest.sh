#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Run inside a DPU or its privileged NICo-agent container.
set -euo pipefail
[[ $(command -v flint) == /usr/bin/flint ]]
dpkg-query -S /usr/bin/flint
flint -v
psid=${1:-VMCTL_SOFTWARE}
device=/dev/mst/mt41692_pciconf0
if [[ $psid == MT_0000001875 ]]; then
  device=/dev/mst/mt41695_pciconf0
fi
report=$(flint -d "$device" q full)
printf '%s\n' "$report"
for field in 'FW Version' 'FW Release Date' 'Part Number' 'Description' 'Product Version' 'Base MAC'; do
  grep -Eq "^${field}:[[:space:]]+[^[:space:]]" <<<"$report"
done
[[ $(awk '/^PSID:/ {print $2}' <<<"$report") == "$psid" ]]

# NICo filters successful Flint queries by this product family.
grep -Eq '^Description:.*BlueField' <<<"$report"
