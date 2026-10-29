#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
example=$(cd -- "$(dirname -- "$0")/../.." && pwd)
for test in "$example"/*-test.py; do
    python3 "$test"
done
python3 "$example/../rshim/stage-daemon-test.py"
