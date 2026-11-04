#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
printf '%s\n' 'iperf3 iperf3/start_daemon boolean false' | debconf-set-selections
apt-get update
apt-get install -y --no-install-recommends iperf3 ethtool iputils-ping
apt-get clean
rm -rf /tmp/mlx5-endpoint /var/lib/apt/lists/*
