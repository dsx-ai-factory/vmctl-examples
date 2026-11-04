#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
test_dir=$(cd -- "$(dirname -- "$0")" && pwd)
for test in "$test_dir"/test-*.py; do
  python3 "$test"
done
