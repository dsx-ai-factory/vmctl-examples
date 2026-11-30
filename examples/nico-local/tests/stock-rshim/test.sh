#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
example=$(cd -- "$(dirname -- "$0")/../.." && pwd)
python3 "$example/rshim/profile-test.py"
python3 "$example/rshim/prepare-targets-test.py"
python3 "$example/../rshim/stock-bfb-test.py"
python3 "$example/../rshim/cloud-config-test.py"
python3 "$example/../rshim/prepare-root-test.py"
python3 "$example/../rshim/stage-daemon-test.py"
