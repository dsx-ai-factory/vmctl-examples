#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
# Operator-owned extension point in NICo's BF4 flavor, executed before OVS.
# Leave 16 GiB for Linux and the services on each 24 GiB emulated DPU.
echo 4096 > /sys/kernel/mm/hugepages/hugepages-2048kB/nr_hugepages
actual=$(cat /sys/kernel/mm/hugepages/hugepages-2048kB/nr_hugepages)
[[ $actual == 4096 ]] || { echo "Expected 4096 hugepages, found $actual" >&2; exit 1; }
