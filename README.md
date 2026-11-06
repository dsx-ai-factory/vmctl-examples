<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Example labs

These labs show what's possible with vmctl: networks of machines, management
controllers, and virtual devices working together. Browse them for ideas, then
adapt a topology to the behavior you want to explore.

The vmctl getting started labs include walkthroughs. The larger examples
provide configurations and implementation notes with their current validation
scope.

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
| [Getting started with vmctl](https://github.com/NVIDIA-dev/vmctl/blob/main/docs/user/examples/getting-started.md) | Connect an Ubuntu VM to a private network with DHCP and NAT |
| [Four-VM PXE lab](https://github.com/NVIDIA-dev/vmctl/blob/main/docs/user/examples/pxe.md) | Learn how DHCP and PXE install an Ubuntu VM over the network |
| [BMC and Redfish](docs/user/bmc.md) | Explore out-of-band management and automated provisioning |
| [Extend Ubuntu with MicroK8s](https://github.com/NVIDIA-dev/vmctl/blob/main/docs/user/examples/microk8s.md) | Extend vmctl's reusable Ubuntu library image with MicroK8s, then deploy and publish an nginx workload |
| [InfiniBand HCAs](https://github.com/NVIDIA-dev/vmctl-library/blob/main/docs/user/infiniband.md) | Exercise stock Linux verbs, OpenSM, and an experimental virtual InfiniBand cable between two VMs |

For the smallest introduction to vmctl, start with the vmctl
[first-VM tutorial](https://github.com/NVIDIA-dev/vmctl/blob/main/docs/user/first-vm.md).

## Production hardware management stacks

These larger labs combine management services, virtual hardware, and multi-VM
topologies to explore rack-scale workflows:

| Lab | Why you might choose it |
| --- | --- |
| [Weave on BF4/CX9 (draft)](examples/weave/README.md) | Reuse a dedicated provisioned fixture for the full public WeavePhysical selection; records throughput-only failures separately |
| [DPF with DOCA OVS](docs/user/dpf.md) | Install the unchanged NVIDIA BFB through DPF HostAgent and RShim, then offload service chains through the Library mlx5 device and shared docaflow actions |
| [NICo](docs/user/nico.md) | Explore discovery, provisioning, and tenant networking across a control plane, switch, compute systems, DPUs, and BMCs |
| [NVLink GPU fabric](docs/user/nvlink-gpu.md) | Partition GB200 GPUs on two compute trays through an NVLink switch tray's NMX controller, and watch each GPU's `nvidia-smi` follow |

## Prepare to run

Install vmctl first by following the vmctl
[host setup guide](https://github.com/NVIDIA-dev/vmctl/blob/main/docs/user/installation.md).
Follow the selected lab's guide from the repository that owns it.
[Get the examples sources](docs/source-dependencies.md) when exploring BMC, DPF,
or NICo configurations.

Use the installed `vm` command. Build parent images before child images, then
follow the lab's startup and validation steps.

## Verify and clean up

Use the checks in the selected lab's guide to verify the behavior you need.
A successful image build alone does not establish that provisioning or network
forwarding works. Each lab records its tested scope and remaining limitations.

Use that lab's cleanup commands when finished. Deleting a checkout does not
stop or remove running VMs.

## Licensing and contributions

First-party source is licensed under [MIT](LICENSE). This project is currently
not accepting contributions; see [CONTRIBUTING.md](CONTRIBUTING.md).

Source dependencies are separate projects and retain their own licenses:

| Source dependency | Repository | License at the recorded pin |
| --- | --- | --- |
| `deps/vmctl` | [source](https://github.com/NVIDIA/vmctl) | [Apache-2.0](deps/vmctl/LICENSE) |
| `deps/vmctl-library` | [source](https://github.com/NVIDIA/vmctl-library) | [MIT](deps/vmctl-library/LICENSE) |
| `deps/vmctl-library/deps/vmctl` | [source](https://github.com/NVIDIA/vmctl) | [MIT](deps/vmctl-library/deps/vmctl/LICENSE) |
