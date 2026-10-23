#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
profile=$(cd -- "$(dirname -- "$0")" && pwd)
"$profile/../scripts/check-host.sh"
vm stack down --force -f "$profile/vm.yaml"
