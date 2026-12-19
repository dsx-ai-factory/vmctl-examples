#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# The device builder copies only the main module into its build sandbox.
set -euo pipefail
root=${1:?workspace root}
mkdir -p "$root/build"
stage=$(mktemp -d "$root/build/.bf4.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
cp -a "$root/devices/bf4/." "$stage/"
mkdir -p "$stage/deps"
cp -a "$root/devices/mlx5/shared" "$stage/deps/mlx5"
cp -a "$root/devices/mlx5/docaflow" "$stage/docaflow"
cp "$root/LICENSE" "$stage/docaflow/LICENSE"
sed -i -e 's@=> ../mlx5/shared$@=> ./deps/mlx5@' \
       -e 's@=> ../mlx5/docaflow$@=> ./docaflow@' \
       -e 's@=> ../../deps/vmctl$@=> ../..@' "$stage/go.mod"
target=$root/build/bf4
if [[ -e $target ]]; then
  grep -qx 'module github.com/NVIDIA/vmctl/devices/bf4' "$target/go.mod"
  mv "$target" "$stage.previous"
fi
mv "$stage" "$target"
rm -rf "$stage.previous"
