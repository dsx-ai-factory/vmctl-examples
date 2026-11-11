#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
# Build Scout's protocol peer from the same pinned, unmodified Nico source.
set -euo pipefail
[[ $# == 1 ]] || { echo 'usage: build-scout-supervisor.sh NICO_SOURCE' >&2; exit 2; }
source_dir=$(cd -- "$1" && pwd)
builder=build-artifacts-container-cross-aarch64:latest
target_dir="$source_dir/target-astra-supervisor"
cargo_home=/var/cache/nico-astra-supervisor/cargo
if ! docker image inspect "$builder" >/dev/null 2>&1; then
  docker build "$source_dir/dev/docker" \
    --file "$source_dir/dev/docker/Dockerfile.build-artifacts-container-cross-aarch64" \
    --tag "$builder"
fi
mkdir -p "$target_dir" "$cargo_home"
docker run --rm --volume "$source_dir:/carbide" --volume "$cargo_home:/cargo" \
  --workdir /carbide --env CARGO_HOME=/cargo \
  --env CARGO_TARGET_DIR=/carbide/target-astra-supervisor --env CARGO_BUILD_JOBS=4 \
  --env VERSION=v0.0.0-vm "$builder" \
  cargo build --locked --release --target=aarch64-unknown-linux-gnu \
    -p carbide-libmlx --bin mlx-firmware-supervisor
docker run --rm --volume "$source_dir:/carbide" "$builder" \
  bash -ceu 'aarch64-linux-gnu-strip /carbide/target-astra-supervisor/aarch64-unknown-linux-gnu/release/mlx-firmware-supervisor
    bash /carbide/scripts/check-aarch64-pagesize.sh /carbide/target-astra-supervisor/aarch64-unknown-linux-gnu/release/mlx-firmware-supervisor'
install -m 0755 "$target_dir/aarch64-unknown-linux-gnu/release/mlx-firmware-supervisor" \
  /usr/share/nico/mlx-firmware-supervisor
rm -rf "$target_dir" "$cargo_home"
