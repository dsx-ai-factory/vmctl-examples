#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
unset NICO_LOCAL_DPU_BMC_FIRMWARE
printf archive >archive
printf firmware >payload
sed -e "s/^deb_sha=.*/deb_sha=$(sha256sum archive | cut -d' ' -f1)/" \
    -e "s/^fw_sha=.*/fw_sha=$(sha256sum payload | cut -d' ' -f1)/" \
    "$here/../../fetch-bmc-firmware.sh" >fetch
curl() {
  while [[ $1 != --output ]]; do shift; done
  echo fetch >>calls
  cp archive "$2"
}
dpkg-deb() {
  echo unpack >>calls
  tar -cf - --transform='s|^payload$|./lib/firmware/mellanox/bmc/bf3-bmc-fw.fwpkg|' payload
}
export -f curl dpkg-deb
cache="cache with spaces"
[[ $(NICO_LOCAL_DPU_BMC_FIRMWARE="local image" bash fetch "$cache") == "local image" ]]
[[ ! -e calls ]]
file=$(bash fetch "$cache")
cmp payload "$file"
[[ $(bash fetch "$cache") == "$file" ]]
[[ $(wc -l <calls) == 2 ]]
echo stale >"$file"
bash fetch "$cache" >/dev/null
cmp payload "$file"
rm "$file"
echo invalid >payload
if bash fetch "$cache" 2>err; then exit 1; fi
grep -q 'firmware SHA-256 mismatch' err
echo invalid >archive
if bash fetch "$cache" 2>err; then exit 1; fi
grep -q 'archive SHA-256 mismatch' err
[[ ! -e "$file" && $(grep -c unpack calls) == 3 ]]
