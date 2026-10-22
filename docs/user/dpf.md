<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# DPF lab

Explore DPU provisioning with separate management and DPU clusters, two
compute/DPU systems, their management controllers, and a network probe.

## What to explore

Use the lab to follow how DPF installs and manages DPU software. The topology
makes the management services and the machines they control visible as separate
parts of the experiment.

## A starting point

The [lab sources](../../examples/dpf/) provide the stack and workflows. Start
with that topology, then adapt it to the provisioning question you want to
answer. Its validation records distinguish build checks from live provisioning
and forwarding checks.

Direct builds from the [examples](https://github.com/NVIDIA-dev/vmctl-examples) checkout currently need dependency-path
updates: `build.sh` expects `library/nico/source.env` at the repository
root, where it is absent. End-to-end deployment from this checkout has not
been qualified.
