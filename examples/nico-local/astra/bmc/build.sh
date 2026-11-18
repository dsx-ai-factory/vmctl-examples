#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -eu
[ "$#" -eq 2 ] && [ "$2" = --local ] || {
  echo 'usage: build.sh IMAGE_REFERENCE --local (never publishes)' >&2; exit 2;
}
case "$1" in *[!A-Za-z0-9._:/@-]*|'') echo 'invalid image reference' >&2; exit 2;; esac
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$script_dir/source.env"
engine=${BMC_MOCK_CONTAINER_ENGINE:-podman}
case "$engine" in docker|podman) ;; *) echo 'unsupported container engine' >&2; exit 2;; esac
case $(uname -m) in aarch64) arch=arm64;; x86_64) arch=amd64;; *) exit 2;; esac
work=$(mktemp -d /tmp/nico-astra-bmc.XXXXXX)
trap 'rm -rf -- "$work"' EXIT HUP INT TERM
printf '%s  %s\n' "$BMC_MOCK_UPSTREAM_ARCHIVE_SHA256" "$script_dir/source.tar.gz" | sha256sum --check
tar -xzf "$script_dir/source.tar.gz" --strip-components=1 -C "$work"
patch --batch --fuzz=0 --directory "$work" -p1 < "$script_dir/astra-bmc.patch"
cp "$script_dir/Containerfile" "$work/Containerfile.astra"
"$engine" build --platform "linux/$arch" \
  --build-arg "BUILDPLATFORM=linux/$arch" --build-arg "TARGETPLATFORM=linux/$arch" \
  --build-arg "TARGETARCH=$arch" --build-arg VERSION=nico-astra-v1 \
  --build-arg CI_COMMIT_SHORT_SHA=5bd234db9575 \
  -t "$1" -f "$work/Containerfile.astra" "$work"
