<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: Apache-2.0
-->

# Shared stock-BFB inputs

[stock-bfb.json](stock-bfb.json) pins the original NVIDIA download and its
SHA256. `stock-bfb.py` verifies an existing file or downloads a verified cache
entry. The BFB is never checked into this repository or repackaged as a raw
disk. Changing its pin requires qualifying both consumers:

- [DPF HostAgent profile](../dpf/rshim/README.md)
- [NICo Redfish/BMC profile](../nico-local/rshim/README.md)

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

The bundle contains hardware firmware payloads, but these profiles disable
physical firmware updates and exercise the OS installation path. A stock BFB
installation does not imply that physical BlueField firmware runs in the VM.
