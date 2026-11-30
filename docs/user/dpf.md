<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# DPF lab with DOCA OVS

Install the unchanged NVIDIA BFB onto two virtual DPUs through DPF 26.4
HostAgent and RShim. The six-VM topology has a management cluster, a DPU
control plane, two hosts and two DPUs. Each host accesses its paired DPU
through an emulated RShim device.

## What to explore

Follow the stock installer, DPF's external reboot requests and installed-OS
verification through RShim serial login. The checksum-pinned BFB supplies the
DPU OS; a separate DPUFlavor configures the virtual board. Physical firmware
flashing is disabled. The installed vendor DOCA OVS uses a userspace `netdev`
datapath, DPDK ports, hardware offload and the unchanged vendor OVS CNI. DPF
owns the service chains. The pinned Library mlx5 device executes packet
rewrites through its shared `docaflow` module.

## A starting point

Use native ARM64 Linux with KVM, the installed `vm` matching its user daemon,
and at least 64 GiB of guest RAM plus host and build overhead. See the
[lab README](../../examples/dpf/README.md) for dependencies and the topology.
Run from the [composed source workspace](../source-dependencies.md):

```sh
git submodule update --init --recursive
./source-workspace bash
bash examples/dpf/build.sh
bash examples/dpf/test-configs/build-runner.sh /absolute/path/dpf-runner
bash examples/dpf/test-configs/build-images.sh /absolute/path/dpf-runner /absolute/path/dpf-images
bash examples/dpf/up.sh
bash examples/dpf/bootstrap.sh
bash examples/dpf/configure.sh /absolute/path/dpf-images
bash examples/dpf/provision.sh /absolute/path/reboot-evidence
```

`provision.sh` waits for both DPUs to reach Ready, verifies the external
reboots, and checks cloud-init and recovery login through each RShim console.
The stack and VM names use the `dpf-doca` prefix. This replaces the former
kernel OVS profile in `examples/dpf`; the repository has one DPF stack.

For optional upstream acceptance cases, run the following **instead of**
`provision.sh` on a fresh configured stack:

```sh
bash examples/dpf/run-core.sh /absolute/path/dpf-runner all /absolute/path/reboot-evidence
```

Collect evidence before removing the lab, including after a failure:

```sh
bash examples/dpf/collect.sh /absolute/path/dpf-evidence
bash examples/dpf/down.sh
```

On Spark5, both DPUs passed provisioning, external reboot and serial-login
checks. DOCA forwarding checks verified advancing offload counters, routed
MAC/TTL rewrites and packet checksums, including MTU 9000. The source directory
consolidation was checked locally; the live results predate that consolidation.
The optional upstream acceptance cases remain unqualified. See the
[validation record](../../examples/dpf/VALIDATION.md) for the tested scope,
measured throughput and historical kernel OVS baseline.
