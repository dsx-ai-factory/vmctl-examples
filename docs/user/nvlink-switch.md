<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# NVLink switch lab

Run NICo with the Rack Management Service (RMS) and one NVLink switch tray,
then watch NICo enroll the tray and RMS configure its scale-up fabric.

## What to explore

Follow a switch tray from an expected-switch record to a Ready switch:

- NICo's site explorer classifies the tray's BMC.
- RMS installs certificates on the tray's NVOS.
- Rack maintenance has RMS configure the fabric manager.
- NICo's NVLink monitor reaches the tray's NMX controller over mutual TLS.

## A starting point

The lab's NICo image adds RMS, built from source, to NICo's own images. The
switch tray is vmctl-library's simulated NVOS (`library/nvswitch-arm64`) and
a BMC on the NVSwitch tray profile. The [lab sources](../../examples/nvlink-switch/)
contain its configuration, enrollment and checks. The lab runs on native
arm64 hosts.
