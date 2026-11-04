#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
cloud-init status --wait
export DEBIAN_FRONTEND=noninteractive
sha256sum -c /tmp/upstream.sha256
apt-get update
apt-get install -y --no-install-recommends \
    python3-pyverbs=61.0-2ubuntu3 perftest=25.01.0+0.80-1build1 \
    build-essential curl ca-certificates unzip zip libibverbs-dev pkg-config
install -d -m 0755 /opt/upstream/rdma-core /opt/upstream/google-rdma-unit-test /opt/upstream/build-records
tar -xzf /tmp/rdma-core.tar.gz --strip-components=1 -C /opt/upstream/rdma-core
tar -xzf /tmp/google-rdma-unit-test.tar.gz --strip-components=1 -C /opt/upstream/google-rdma-unit-test
install -m 0755 /tmp/bazel-7.2.1-linux-x86_64 /usr/local/bin/bazel
install -m 0644 /tmp/upstream-sources.json /tmp/upstream.sha256 /tmp/runtime-sources.json /opt/upstream/
install -m 0644 /tmp/base-image-layers.txt /opt/upstream/build-records/
dpkg-query -W -f='${binary:Package}\t${Version}\n' \
    python3-pyverbs libibverbs1 libibverbs-dev ibverbs-providers perftest \
    gcc g++ libc6 python3 > /opt/upstream/build-records/packages.tsv
python3 -c 'import pyverbs; import pyverbs.device; print(pyverbs.__file__)' \
    > /opt/upstream/build-records/pyverbs-import.log
# A missing suite is an image-build failure, never an implicit runtime skip.
set +e
GOOGLE_BUILD_JOBS=4 GOOGLE_BUILD_TIMEOUT=1800 bash /tmp/build-google.sh /opt/upstream/google \
    > /opt/upstream/build-records/google-build.log 2>&1
result=$?
set -e
printf '%s\n' "$result" > /opt/upstream/build-records/google-build.exit
if [[ $result != 0 ]]; then
    cat /opt/upstream/build-records/google-build.log >&2
    exit "$result"
fi
python3 - <<'PY'
import hashlib, json
from pathlib import Path
for filename, expected in json.loads(Path('/opt/upstream/runtime-sources.json').read_text()).items():
    if hashlib.sha256(Path(filename).read_bytes()).hexdigest() != expected:
        raise SystemExit('Upstream source changed: ' + filename)
PY
cloud-init clean --logs
rm -f /var/lib/dbus/machine-id
truncate -s 0 /etc/machine-id
