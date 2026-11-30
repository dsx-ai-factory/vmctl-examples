#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
python3 "$(dirname -- "$0")/test.py"
python3 "$(dirname -- "$0")/test-go-source.py"
