#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
example=$(cd -- "$(dirname -- "$0")/.." && pwd)
source "$example/versions.env"
[[ $# == 2 ]] || { echo 'Usage: build-images.sh RUNNER_DIRECTORY OUTPUT_DIRECTORY' >&2; exit 2; }
[[ $(uname -m) == aarch64 ]] || { echo 'Build the test images on a native ARM64 host.' >&2; exit 1; }
runner=$(cd -- "$1" && pwd)
[[ $(cat "$runner/version") == "$DPF_VERSION" ]] || { echo 'Runner version does not match versions.env.' >&2; exit 1; }
[[ ! -e $2 ]] || { printf 'Output already exists: %s\n' "$2" >&2; exit 1; }
mkdir -p -- "$2/dummy"
output=$(cd -- "$2" && pwd)
repo=$(cd -- "$example/../.." && pwd)
# Copy source, revision and patch before building; Docker tracks these inputs
# in the derivative image layer just as vm does for the BMC image context.
mkdir -p "$output/rshim-hostdriver" "$output/rshim-operator"
python3 "$repo/examples/rshim/stage-daemon.py" \
  "$repo/devices/rshim/guest" "$output/rshim-hostdriver/guest"
cp "$example/test-configs/rshim-images/Dockerfile.hostdriver" "$output/rshim-hostdriver/Dockerfile"
cp "$example/test-configs/rshim-images/Dockerfile.operator" "$output/rshim-operator/Dockerfile"
namespace=${DPF_IMAGE_NAMESPACE:-nvcr.io/0494871591892252/devtech-core}
dummy="$namespace/dpf-e2e-dummydpuservice:$DPF_VERSION"
netutils="$namespace/dpf-e2e-netutils:$DPF_VERSION"
cd "$runner/source"
CGO_ENABLED=0 GOMAXPROCS=4 go build -p 4 -o "$output/dummy/dummydpuservice" ./cmd/dummydpuservice
cat >"$output/dummy/Dockerfile" <<'DOCKER'
FROM scratch
COPY dummydpuservice /dummydpuservice
ENTRYPOINT ["/dummydpuservice"]
DOCKER
docker build --platform linux/arm64 -t "$dummy" "$output/dummy"
docker build --platform linux/arm64 -t "$netutils" -f Dockerfile.netutils .
# DMS owns its RShim process inside the released HostAgent image. Preserve
# its tools and entrypoint, replacing only the daemon with the pinned build.
system_base="nvcr.io/nvidia/doca/dpf-system:$DPF_VERSION"
dms="192.168.50.10:5000/rshim-tests/dpf-hostdriver:$DPF_VERSION"
operator="192.168.50.10:5000/rshim-tests/dpf-system-rshim:$DPF_VERSION"
docker pull --platform linux/arm64 "$system_base"
container=$(docker create --entrypoint /manager "$system_base")
trap 'docker rm "$container" >/dev/null' EXIT
docker cp "$container:/etc/dpf-defaults.yaml" "$output/rshim-operator/dpf-defaults.yaml"
docker rm "$container" >/dev/null
trap - EXIT
hostdriver_base=$(python3 "$example/test-configs/rshim-images/prepare-defaults.py" \
  "$output/rshim-operator/dpf-defaults.yaml" "$DPF_VERSION" "$dms")
docker pull --platform linux/arm64 "$hostdriver_base"
docker build --platform linux/arm64 --build-arg "BASE_IMAGE=$hostdriver_base" \
  -t "$dms" "$output/rshim-hostdriver"
docker build --platform linux/arm64 --build-arg "BASE_IMAGE=$system_base" \
  -t "$operator" "$output/rshim-operator"
# Stage infrastructure images with the service images. Deployment must not
# depend on a public pull, and the registry cannot pull its own first image.
registry=docker.io/library/registry:2.8.3
forwarder=docker.io/alpine/socat:1.8.0.3
docker pull --platform linux/arm64 "$registry"
docker pull --platform linux/arm64 "$forwarder"
docker save -o "$output/images.tar" "$dummy" "$netutils" "$registry" "$forwarder" "$dms" "$operator"
# HostAgent uses IfNotPresent. Import its exact reference on both workers so
# bootstrap does not depend on registry trust or pulls inside the worker OS.
docker save -o "$output/dms-image.tar" "$dms"
printf '%s\n' "$dummy" "$netutils" "$registry" "$forwarder" "$dms" "$operator" >"$output/references"
(cd "$output" && sha256sum images.tar dms-image.tar >SHA256SUMS)
printf 'Native DPF test images: %s\n' "$output"
