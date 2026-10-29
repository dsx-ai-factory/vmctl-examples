#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Removes every VM, network and volume of the lab.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$example_dir"
"${VM_BIN:-vm}" stack down --force --volumes
