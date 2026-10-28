#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
# Runs inside the vm-managed BMC image build.
set -euo pipefail
[[ $(uname -m) == aarch64 ]]
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl libfuse2t64 libusb-1.0-0 libpci3 libudev1 libcap2 zlib1g pciutils pv python3 \
  build-essential autoconf automake pkg-config libpci-dev libusb-1.0-0-dev libfuse3-dev patch
if ! modprobe cuse; then
  apt-get install -y --no-install-recommends "linux-modules-extra-$(uname -r)"
  modprobe cuse
fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
curl --fail --location --retry 3 --connect-timeout 30 \
  https://linux.mellanox.com/public/repo/doca/3.4.0/ubuntu24.04/arm64-sbsa/pool/rshim_2.7.3-0.g17aaf11.2604086_arm64.deb \
  -o "$work/rshim.deb"
printf '%s  %s\n' b796cf5ec6b665acfb957f83df5a6a6be5b505bf5c3e67aaa10fa913e8f31cbb "$work/rshim.deb" | sha256sum -c
dpkg-deb --extract "$work/rshim.deb" "$work/package"
install -m 0755 "$work/package/usr/sbin/"* /usr/local/sbin/
install -D -m 0644 "$work/package/usr/share/doc/rshim/copyright" /usr/share/doc/nico-local-rshim/copyright
# Keep the released bfb-install tool and replace only the daemon. The pinned
# source, patch and build helper are image inputs before vm's cache lookup.
bash /tmp/rshim-install/guest/build.sh --prefix /usr/local --destdir /
install -D -m 0644 /tmp/rshim-install/stock-bfb.json /usr/share/nico-local/rshim/stock-bfb.json
cat >/etc/systemd/system/nico-local-rshim.service <<'UNIT'
[Unit]
Description=NVIDIA RShim for the virtual DPU BMC
After=systemd-modules-load.service
Before=nico-local-bmc-proxy.service
[Service]
ExecStartPre=/sbin/modprobe cuse
ExecStartPre=/sbin/modprobe tun
ExecStart=/usr/local/sbin/rshim --force --foreground
Restart=on-failure
TimeoutStopSec=20
[Install]
WantedBy=multi-user.target
UNIT
# First boot enables this only on DPU BMCs with the declared RShim attachment.
systemctl daemon-reload
