#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
directory=$(cd -- "$(dirname -- "$0")" && pwd)
python3 "$directory/test-daemon.py"
python3 "$directory/test-cache.py"
