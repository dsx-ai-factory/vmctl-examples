<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# NVLink GPU fabric lab

Run an NVLink switch tray and two GB200 compute trays, partition their GPUs
through the switch's NMX controller, and watch each GPU's own `nvidia-smi`
follow.

## What to explore

Follow a partition from the switch to the GPUs:

- The switch's NMX controller groups GPUs from both trays into partitions.
- The switch tells each GPU its fabric state over the GPU's own NVLink.
- On each compute tray, NVIDIA's `nvidia-smi -q` reports that state, the
  partition as clique, and the switch's NVLink domain as cluster UUID.

## A starting point

The switch tray is vmctl-library's simulated NVOS (`library/nvswitch-arm64`).
Each compute tray is an Ubuntu VM with vmctl-library's simulated GB200 GPU
device (`devices/nvidia_gpu`) and its guest stack. No fabric manager runs;
you create partitions yourself on the switch. The
[lab sources](../../examples/nvlink-gpu/) contain the topology, image and
walkthrough. The lab runs on native arm64 hosts.

For the same fabric managed end to end by NICo and the Rack Management
Service, see the [NICo lab](nico.md)'s NVLink rack.
