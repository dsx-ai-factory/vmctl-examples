#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Builds the lab's images, starts the lab, enrolls the switch tray and waits
# for NICo to report it Ready with its fabric configured.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
VM_BIN=${VM_BIN:-vm}

bash "$example_dir/prepare.sh"
(cd "$example_dir" && "$VM_BIN" stack up --force)
bash "$example_dir/enroll.sh"
bash "$example_dir/verify.sh"
