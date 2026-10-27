<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: Apache-2.0
-->

# Shared stock-BFB inputs

[stock-bfb.json](stock-bfb.json) pins the original NVIDIA download and its
SHA256. `stock-bfb.py` verifies an existing file or downloads a verified cache
entry. The BFB is never checked into this repository or repackaged as a raw
disk. Changing its pin requires qualifying both consumers:

- [DPF HostAgent example](../dpf/README.md)
- [NICo Redfish/BMC profile](../nico-local/rshim/README.md)

RShim is an emulated device, attached to a host VM for DPF or to an existing
BMC VM for NICo. QEMU exposes its PCI function in that VM; no separate RShim
VM is created. A RShim device package contains the emulation implementation.
The consuming VM's disk image contains the NVIDIA userspace tools that access
it, while the BFB supplies the OS installed onto the paired DPU's disk.

```mermaid
flowchart LR
    BFB[Unchanged NVIDIA BFB] --> DPF[DPF provisioning]
    DPF -->|HostAgent| Host[DPF host VM]
    DPF -->|Redfish SimpleUpdate| BMC[NICo DPU BMC VM]
    Host -->|RShim boot stream| RShim[Core RShim device]
    BMC -->|vendor bfb-install| RShim
    RShim -->|managed boot media and power| DPU[DPU VM]
    DPU -->|stock installer| Disk[Virtio root disk]
    DPU <-->|serial UART| RShim
    RShim <-->|console character device| Login[DPU recovery login]
```

The two provisioning routes are separate example topologies. Both pass virtual
platform settings in `bf.cfg`, preserve the vendor BFB bytes, and use core's
existing device lifecycle and database media ownership. They add no vmctl stack
schema fields or database migrations.

The post-install hook also normalizes DPF 26.4's generated cloud-init seed:
it removes the obsolete debug block and preserves file permissions as octal
strings. The supported `ubuntu_PASSWORD` override disables the default Ubuntu
password; the separately configured recovery account remains available. These
settings are supplied outside the vendor BFB.

RShim is the main DPF workflow under `examples/dpf/`. Its provisioning,
external reboot, cloud-init and serial-login checks passed on both DPUs under
the former nested layout. The relocated entrypoints and optional upstream
acceptance cases have not been rerun; see the [DPF validation record](../dpf/VALIDATION.md).

NICo's October 26 rerun cleared the modeled UEFI/BSP mismatch and DevX
completion-queue failure across all three DPUs, with native OVS initialization
passing on six modeled ports. The stock profile now restores management DHCP
while preserving site DNS. Installation-hook and netplan regressions pass;
recorded diagnostic interventions restored registry access and HBN readiness.
The next run confirmed firmware acceptance, all six completion queues and
management DHCP/DNS on all three DPUs without intervention. It also reproduced
an installed-OS boot stall after NICo's platform-setup restart on two DPUs.
The cause remains unresolved, so full qualification is still pending. See the
[NICo profile status](../nico-local/rshim/README.md) for scope.

The bundle contains hardware firmware payloads, but these profiles disable
physical firmware updates and exercise the OS installation path. A stock BFB
installation does not imply that physical BlueField firmware runs in the VM.
