#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
python3 "$(dirname -- "$0")/test.py"
(cd "$(dirname -- "$0")/../../../.." && go test ./examples/nico-local/src/bmc-proxy)
