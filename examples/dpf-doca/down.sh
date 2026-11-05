#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
profile=$(cd -- "$(dirname -- "$0")" && pwd)
"$profile/scripts/check-host.sh"
exec vm stack down -f "$profile/vm.yaml" "$@"
