<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# BMC and Redfish lab

Explore how management controllers and provisioning services cooperate to
install compute nodes. This example separates management and data networks,
with a gateway connecting the services that need to communicate.

## What to explore

Follow a blank node through inventory, a management reset request, network
installation, and boot from its installed disk. It is a starting point for
experiments with out-of-band management and automated provisioning.

## A starting point

The [lab sources](../../examples/bmc-redfish/) describe the six machines and
include startup, verification, and cleanup workflows. This example models reset
through a node-side relay; it does not demonstrate powering on a stopped node.
