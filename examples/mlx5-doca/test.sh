#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
# Own this named stack for the duration of acceptance, including failure cleanup.
"$here/up.sh"
trap '"$here/down.sh"' EXIT
python3 "$here/verify-flow.py" --vendor --artifacts "$here/.artifacts/vendor"
python3 "$here/verify-flow.py"
# Repeat on the same emulator to exercise teardown and resource reuse.
python3 "$here/verify-flow.py" --artifacts "$here/.artifacts/repeat"
"$here/verify-ovs.sh"
