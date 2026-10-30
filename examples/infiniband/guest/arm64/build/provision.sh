#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail

cloud-init status --wait
export DEBIAN_FRONTEND=noninteractive
# Package installation must not activate an SM before the cold-start test.
systemctl mask opensm.service
apt-get update
apt-get install -y --no-install-recommends \
    rdma-core ibverbs-providers ibverbs-utils infiniband-diags opensm perftest \
    iproute2 pciutils python3 gcc libc6-dev libibverbs-dev "linux-modules-$(uname -r)"
for module in mlx5_core mlx5_ib ib_umad ib_uverbs; do
    modinfo "$module" >/dev/null
done
install -d -m 0755 /usr/local/share/infiniband-fixture
gcc -O2 -std=c11 -Wall -Wextra -Werror /tmp/ib-conformance.c \
    -libverbs -o /usr/local/bin/ib-conformance
sha256sum /tmp/ib-conformance.c /usr/local/bin/ib-conformance \
    | tee /usr/local/share/infiniband-fixture/conformance.sha256
dpkg-query -W -f='${binary:Package}\t${Version}\n' \
    rdma-core ibverbs-providers ibverbs-utils infiniband-diags opensm perftest gcc libibverbs-dev \
    | tee /usr/local/share/infiniband-fixture/packages.tsv
uname -r > /usr/local/share/infiniband-fixture/kernel.txt
printf '* soft memlock unlimited\n* hard memlock unlimited\n' \
    > /etc/security/limits.d/90-infiniband.conf
cloud-init clean --logs
rm -f /var/lib/dbus/machine-id
truncate -s 0 /etc/machine-id
