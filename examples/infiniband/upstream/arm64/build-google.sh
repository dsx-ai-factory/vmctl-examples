#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Build the unmodified pinned Google tests inside the guest image recipe.
# Place the source archive beside this script before vm image build.
# Usage: bash build-google.sh [installation_directory]
# Dependencies: build-essential libibverbs-dev curl ca-certificates unzip zip python3.
set -euo pipefail

[[ $(uname -s) == Linux && $(uname -m) == aarch64 ]] || {
    echo 'This build recipe requires native Linux aarch64.' >&2
    exit 2
}
inputs=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
destination=${1:-/opt/rdma-upstream/google}
build_root=${GOOGLE_BUILD_ROOT:-/tmp/rdma-google-build}
revision=bfb14becd4bc2ab1cd6d9081f891ebdae7799366
archive="google-rdma-unit-test.tar.gz"
archive_sha=6824b60a867aa954f28626172108bf6bce4f7ca1ed2604b11d9da8157a3906f8
bazel_version=7.2.1
bazel_sha=5a4cc979353671e438b9469b833924c2361e25a580cc278a75877aedc27c1c53
bazel_url=https://github.com/bazelbuild/bazel/releases/download/7.2.1/bazel-7.2.1-linux-arm64
mkdir -p "$build_root" "$destination/bin" "$destination/provenance"
printf '%s  %s\n' "$archive_sha" "$inputs/$archive" | sha256sum --check --status
source_dir="$build_root/rdma-unit-test-$revision"
mkdir -p "$source_dir"
tar -xzf "$inputs/$archive" --strip-components=1 -C "$source_dir"
bazel=/usr/local/bin/bazel
[[ -f $bazel ]] || { echo "Run prepare.py before building: missing pinned Bazel" >&2; exit 1; }
printf '%s  %s\n' "$bazel_sha" "$bazel" | sha256sum --check --status
chmod 0755 "$bazel"
targets=(device_test pd_test cq_test mr_test qp_test rc_test ud_test)
labels=()
for target in "${targets[@]}"; do labels+=("//unit:$target"); done
cd "$source_dir"
[[ $(cat .bazelversion) == "$bazel_version" ]]
install -m 0644 LICENSE MODULE.bazel .bazelversion .bazelrc "$destination/provenance/"
python3 - "$destination/provenance/source.json" "$revision" "$archive_sha" \
    "$bazel_version" "$bazel_sha" "$bazel_url" "${targets[@]}" <<'PY'
import json, pathlib, sys
output, revision, archive_sha, bazel_version, bazel_sha, bazel_url, *targets = sys.argv[1:]
pathlib.Path(output).write_text(json.dumps({
    'repository': 'https://github.com/google/rdma-unit-test',
    'revision': revision,
    'source_archive_url': 'https://codeload.github.com/google/rdma-unit-test/tar.gz/' + revision,
    'source_archive_sha256': archive_sha,
    'bazel_version': bazel_version, 'bazel_sha256': bazel_sha,
    'bazel_url': bazel_url, 'requested_targets': targets,
    'source_modifications': [],
}, indent=2) + '\n')
PY
"$bazel" --version
timeout --signal=TERM --kill-after=30s "${GOOGLE_BUILD_TIMEOUT:-1800}" \
    "$bazel" --batch --output_user_root="$build_root/bazel-cache" \
    build --jobs="${GOOGLE_BUILD_JOBS:-2}" --color=no --curses=no "${labels[@]}"
if [[ -f MODULE.bazel.lock ]]; then
    install -m 0644 MODULE.bazel.lock "$destination/provenance/"
fi
for target in "${targets[@]}"; do
    install -m 0755 "bazel-bin/unit/$target" "$destination/bin/$target"
    ldd "$destination/bin/$target" > "$destination/provenance/$target.ldd.txt"
done
(cd "$destination" && sha256sum bin/* > provenance/binaries.sha256)
printf 'Built seven unmodified upstream test binaries at %s/bin\n' "$destination"
