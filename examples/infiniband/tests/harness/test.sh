#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
directory=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
for test in \
    "$directory/test.py" \
    "$directory/../advanced/test.py" \
    "$directory/../extended/test.py" \
    "$directory/coexistence_test.py" \
    "$directory/coexistence_host_test.py" \
    "$directory/lifecycle_test.py" \
    "$directory/cancellation_test.py" \
    "$directory/../test_upstream.py"; do
    python3 "$test"
done
