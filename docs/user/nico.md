<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# NICo lab

Model a small fleet with a control plane, a top-of-rack switch, and compute
systems that each have a DPU and management controllers.

## What to explore

Follow machines from discovery through provisioning and tenant allocation.
Use the topology to think through how management, compute, and fabric networks
interact before applying the design to a physical rack.

## A starting point

The example combines reusable images and the mlx5 device into a complete lab.
Adapt the topology to the system you want to investigate. The maintained
[lab sources](../../examples/nico-local/) contain its configuration and workflows.
Fresh provisioning and reboot qualification remain in progress.

Direct builds from the [examples](https://github.com/NVIDIA-dev/vmctl-examples) checkout currently need dependency-path
updates: `prepare.sh` expects `library/nico/source.env` at the repository
root, where it is absent. End-to-end deployment from this checkout has not
been qualified.
