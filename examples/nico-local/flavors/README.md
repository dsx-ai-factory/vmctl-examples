<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Native DOCA flavor

[doca-on-v1.yaml](doca-on-v1.yaml) is the only supported flavor. Image construction
installs its spec into NICo's controller-owned BF3 flavor before hardware is
enrolled. NICo and DPF retain ownership of provisioning; do not apply this
reference manifest over an enrolled cluster.

The DPU image provides vendor DOCA OVS, native socket binding, switchdev setup,
and the OVS startup gate. The flavor supplies NVConfig, hugepage reservation,
HBN configuration, and invokes the native initializer. There is no software
OVS fallback, request translator, or host/VF-link shim.

The BF3 platform installer configures irqbalance to exclude CPU 7 from
interrupt placement. The OVS poll mode driver runs on that CPU in the
eight-vCPU example. Sharing it with the mlx5 subfunction control interrupt
can delay receive queue refills. The exclusion applies to all interrupts
managed by irqbalance. It leaves the choice of destination CPU to irqbalance.

After provisioning or a reboot, allow irqbalance to settle. In the DPU guest,
check the polling CPU with `sudo ovs-appctl dpif-netdev/pmd-stats-show`.
Find the control IRQ numbers with `grep mlx5_sf_ctrl /proc/interrupts` and
check each `/proc/irq/<number>/effective_affinity_list` for overlap. If the
guest CPU layout or polling CPU changes, update the exclusion in
`rshim/prepare-flavor.py` before rebuilding the profile.

Native port initialization and HBN forwarding have worked on Spark. Full
unassisted provisioning, reboot persistence, and performance acceptance must
be rerun with each changed image; see [acceptance](../native-doca-acceptance.md).
