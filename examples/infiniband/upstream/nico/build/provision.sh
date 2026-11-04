#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
cloud-init status --wait
export DEBIAN_FRONTEND=noninteractive
sha256sum -c /tmp/nico-inputs.sha256
apt-get update
apt-get install -y --no-install-recommends \
    build-essential pkg-config protobuf-compiler libprotobuf-dev libudev-dev \
    libssl-dev clang cmake git curl ca-certificates xz-utils
install -d -m 0755 /opt/upstream/nico/source /opt/upstream/nico/build-records /tmp/nico-rust
tar -xJf /tmp/rust-1.97.1-x86_64-unknown-linux-gnu.tar.xz --strip-components=1 -C /tmp/nico-rust
/tmp/nico-rust/install.sh --prefix=/opt/nico-rust --without=rust-docs
tar -xzf /tmp/nico-source.tar.gz --strip-components=1 -C /opt/upstream/nico/source
install -m 0644 /tmp/nico-sources.json /tmp/nico-source-files.sha256 /tmp/nico-source-files.json \
    /tmp/discovery.rs /tmp/check-discovery.py /opt/upstream/nico/
install -m 0644 /tmp/nico-base-image-layers.txt /opt/upstream/nico/build-records/
dpkg-query -W -f='${binary:Package}\t${Version}\n' gcc libc6 libudev1 libudev-dev protobuf-compiler libssl-dev \
    > /opt/upstream/nico/build-records/packages.tsv
bash /tmp/build-nico.sh
rm -rf /tmp/nico-rust /var/tmp/nico-target /var/tmp/nico-cargo
cloud-init clean --logs
rm -f /var/lib/dbus/machine-id
truncate -s 0 /etc/machine-id
