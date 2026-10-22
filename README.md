<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Example labs

These labs show what's possible with vmctl: networks of machines, management
controllers, and virtual devices working together. Browse them for ideas, then
adapt a topology to the behavior you want to explore.

Each example includes a runnable starting point. When you want to try one,
follow its setup, verification, and cleanup instructions.

Unlike Docker, vmctl does not provide networking infrastructure out of the box.
The trade-off is that you can deploy and test your own networking stack, then
validate it with emulated hardware. The labs below show ways to explore those
ideas, from a small DHCP and NAT network to PXE boot and larger hardware
management workflows.

## Getting started labs

Start with a small network, then explore network boot and hardware management.
The MicroK8s example shows how to extend an Ubuntu base with your own reusable
software image layer, then deploy a workload on it.

| Lab | Why you might choose it |
| --- | --- |
| [Getting started with vmctl](https://github.com/NVIDIA-dev/vmctl/blob/main/GETTING_STARTED.md) | Connect an Ubuntu VM to a private network with DHCP and NAT |
| [Four-VM PXE lab](https://github.com/NVIDIA-dev/vmctl/blob/main/examples/simple-pxe/README.md) | Learn how DHCP and PXE install an Ubuntu VM over the network |
| [BMC and Redfish](docs/user/bmc.md) | Explore out-of-band management and automated provisioning |
| [Extend Ubuntu with MicroK8s](https://github.com/NVIDIA-dev/vmctl/blob/main/examples/microk8s/README.md) | On x86_64 or AArch64, extend vmctl's reusable Ubuntu library image with MicroK8s, then deploy and publish an nginx workload |

For the smallest introduction to vmctl, start with the core
[first-VM tutorial](https://github.com/NVIDIA-dev/vmctl/blob/main/docs/user/first-vm.md).

## Production hardware management stacks

These larger labs combine management services, virtual hardware, and multi-VM
topologies to explore rack-scale workflows:

| Lab | Why you might choose it |
| --- | --- |
| [NICo local](docs/user/nico.md) | Explore discovery, provisioning, and tenant networking across a control plane, switch, compute systems, DPUs, and BMCs |
| [DPF](docs/user/dpf.md) | Follow DPF provisioning and DPU software management across management and DPU clusters |

## Prepare to run

Follow [source workspace setup](docs/source-dependencies.md) to obtain the
pinned library and core sources. Each lab describes its topology, inputs, and
tested behavior.

Use the installed `vm` command. Run commands from the
source workspace when the guide requires core or library paths. Build parent
images before child images, then follow the lab's startup and validation steps.

## Verify and clean up

Use the checks in the selected lab's guide to verify the behavior you need.
A successful image build alone does not establish that provisioning or network
forwarding works. Each lab records its tested scope and remaining limitations.

Use that lab's cleanup commands when finished. Removing the source workspace
does not stop or remove running VMs.
