#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Builds the images, starts the switch tray and both compute trays, enables
# the switch's NMX controller, and walks the GPUs through NMX-C partitions
# (verify.sh). The lab stays up; down.sh removes it.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
VM_BIN=${VM_BIN:-vm}
export VM_BIN

"$example_dir/prepare.sh"
(cd "$example_dir" && "$VM_BIN" stack up)
"$example_dir/nmxc.sh" enable
"$example_dir/verify.sh"
