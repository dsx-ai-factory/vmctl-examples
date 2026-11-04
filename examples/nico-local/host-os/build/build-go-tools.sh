#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
case "$(uname -m)" in x86_64) arch=amd64;; aarch64) arch=arm64;; *) exit 1;; esac
bash /tmp/go-source/image-build-go.sh /tmp/go-source "$arch" /tmp/nico-local-tenant-bgp ./examples/nico-local/src/tenant-bgp
