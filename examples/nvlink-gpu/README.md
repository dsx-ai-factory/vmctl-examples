<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# NVLink GPU fabric lab

One NVLink switch tray and two GB200 compute trays, without a fabric manager.
Every GPU has its own NVLink to the switch. Partitions you create on the
switch's NMX controller reach each GPU's `nvidia-smi`.

```
   compute-1 (tray 0, slot 1)            compute-2 (tray 1, slot 2)
   GPU modules 1 2 3 4                   GPU modules 1 2 3 4
           │ │ │ │                               │ │ │ │
   nvlink-gpu-t1g1..4                    nvlink-gpu-t2g1..4
           └─┴─┴─┴──────────┐   ┌───────────────┴─┴─┴─┘
                         nvswitch (simulated NVOS)
                 NMX-C partitions = bridges over GPU links
```

## Run

On a native arm64 host with KVM, with `library/ubuntu-26.04-arm64:latest`
built from vmctl-library (`deps/vmctl-library`):

```sh
./examples/nvlink-gpu/run.sh     # build, start, enable NMX-C, walk the partitions
./examples/nvlink-gpu/verify.sh  # walk the partitions again
./examples/nvlink-gpu/down.sh    # remove the lab
```

`run.sh` builds two images (`prepare.sh`), starts the stack, enables the
switch's NMX controller (`nmxc.sh enable`), then runs `verify.sh`. That script
reads each GPU's fabric GUID from `nvidia-smi` on its own tray, partitions by
those GUIDs on the switch, and after each step checks every GPU's
`nvidia-smi -q` fabric section:

1. A factory switch holds every GPU in the default partition 32766.
2. Two tenants, each spanning both trays: modules 1-2, and modules 3-4.
3. Deleting the first tenant's partition leaves its GPUs not started.

## Explore by hand

```sh
./examples/nvlink-gpu/nmxc.sh list                      # partitions and GPU fabric GUIDs
./examples/nvlink-gpu/nmxc.sh create mine 0x... 0x...   # by fabric GUID
./examples/nvlink-gpu/nmxc.sh delete <partition-id>
vm shell compute-1 -- nvidia-smi -q | grep -A6 '^    Fabric$'
vm shell compute-1 -- nvidia-smi --query-gpu=index,platform.module_id,platform.gpu_fabric_guid --format=csv
```

## Images

| Image | Built from | Adds |
| --- | --- | --- |
| `library/nvswitch-arm64` | vmctl-library `library/nvswitch` | Simulated NVOS: NVUE, NMX-C, the NVLink data path and each GPU's fabric state |
| `nvlink-gpu/compute` | `library/ubuntu-26.04-arm64` | The simulated GPUs' guest stack (`devices/nvidia_gpu/guest/install.sh`): stub driver, Mokka's NVML, NVIDIA's `nvidia-smi` |

`vm.yaml` gives the switch the GPUs of both trays (`NVSWITCH_INVENTORY_JSON`).
These are what `nvidia-gpu-tray inventory` prints for each tray's parameters
and link MACs.

## Focused test

`tests/stack` checks that the switch inventory lists exactly the trays' GPUs:
their fabric GUIDs as the GPU device derives them, module IDs, and the switch
NIC on each GPU's network.

```sh
./examples/run-test.sh --test nvlink-gpu/stack
```

## Status

Qualified on an arm64 GB10 host (spark4, 2026-10-28) from no lab VMs:
- `run.sh` built both images, started the lab and enabled NMX-C.
- The walkthrough passed every step, and passed again from the
  non-factory state.
- `down.sh` removed the lab.

Not covered: amd64 hosts, more than one switch tray, GPU-to-GPU traffic.
