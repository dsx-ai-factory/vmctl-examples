#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail

# prepare-stock-bmc.py verifies both supported local formats before use.
if [[ -n ${NICO_LOCAL_DPU_BMC_FIRMWARE:-} ]]; then
  printf '%s\n' "$NICO_LOCAL_DPU_BMC_FIRMWARE"
  exit 0
fi

cache=${1:?Expected firmware cache directory}
url=https://linux.mellanox.com/public/repo/doca/3.4.0/ubuntu24.04/arm64/bf3-bmc-fw-signed_4.15.0_all.deb
deb_sha=666db15eb3f13576026e41ac80b5e9ad3e3fa1eb3242131446f723b23fbd4657
fw_sha=b6f4c7009afd049614ab8ac041ea9bdc8fa046117b2ab507b77b655dd6149bee
firmware="$cache/bf3-bmc-fw-BF-26.04-8.fwpkg"

verify() {
  [[ $(sha256sum <"$2") == "$1  -" ]]
}

mkdir -p -- "$cache"
if [[ ! -f $firmware ]] || ! verify "$fw_sha" "$firmware"; then
  for tool in curl dpkg-deb tar; do
    command -v "$tool" >/dev/null || { echo "BMC firmware download requires $tool" >&2; exit 1; }
  done
  work=$(mktemp -d "$cache/.bf3.XXXXXXXX")
  trap 'rm -rf -- "$work"' EXIT
  curl --fail --silent --show-error --location --proto '=https' --retry 3 \
    --connect-timeout 30 --max-time 600 --output "$work/bmc.deb" "$url"
  verify "$deb_sha" "$work/bmc.deb" || { echo 'BF3 BMC archive SHA-256 mismatch' >&2; exit 1; }
  dpkg-deb --fsys-tarfile "$work/bmc.deb" |
    tar -xOf - ./lib/firmware/mellanox/bmc/bf3-bmc-fw.fwpkg >"$work/firmware"
  verify "$fw_sha" "$work/firmware" || { echo 'BF3 BMC firmware SHA-256 mismatch' >&2; exit 1; }
  mv -fT -- "$work/firmware" "$firmware"
fi
printf '%s\n' "$firmware"
