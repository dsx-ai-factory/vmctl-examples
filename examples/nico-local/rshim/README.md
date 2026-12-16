<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: MIT
-->

# NICo with a stock BFB

NICo provisions each DPU with the checksum-pinned
[NVIDIA BFB](../../rshim/stock-bfb.json) over RShim. The lab
requires native ARM64 KVM, the merged core RShim implementation, and the
startup/recovery fixes in [vmctl PR #284](https://github.com/NVIDIA-dev/vmctl/pull/284).
The direct core dependency pins that fix for validation.

The stock profile experimentally limits each NICo site-agent worker to two
concurrent Temporal activities. This limits inventory pressure on Core while
preserving its admission control; it also limits other site-agent activities.
The change is applied to the external pinned NICo source during the image
build. Its effect on registration and provisioning has not yet been validated
in a live lab.

The stock profile also requests one CPU and 512 MiB for the standalone
PostgreSQL instance used by Temporal and limits it to two CPUs and 1 GiB.
This increases its previous 500m CPU limit after observed sustained quota
throttling; the revised sizing still requires live validation.

Each stock BlueField-3 BMC connects to its paired DPU over USB RShim.
Preparation verifies the BF-26.04-8 firmware and creates a separate writable
flash image for each board. The host BMC uses the library mock service.

The vendor BFB is stored unchanged in the existing NICo artifact service. The
separate DPUFlavor supplies virtio disk support and virtual-board configuration,
preserving NICo's native DOCA OVS, HBN and stock OVS CNI selection. Physical
firmware flashing is disabled. Firmware-inventory checks still describe the
modeled host BMC inventory; they do not prove that a physical firmware image ran.
The stock profile takes its modeled UEFI and BSP versions from the BFB's
declared inventory, recorded alongside its checksum in `stock-bfb.json`.
`verify-firmware.sh` checks the reported versions against that same pin.
The platform setup is compressed in the flavor to fit DPF's 128 KiB `bf.cfg`
limit. The installation hook decompresses it with the installed Ubuntu's
`gzip`, because the BFB installer initramfs does not provide that command.

From the repository root, enter the composed workspace and follow the normal
NICo workflow:

```sh
git submodule update --init --recursive
./source-workspace bash
bash library/nico/lab/build/cni-image/export-stock.sh /absolute/path/cni-artifacts
export NICO_LOCAL_DPU_BMC_FIRMWARE=/absolute/path/to/verified-bmc-firmware
export NICO_LOCAL_OVS_CNI_ARTIFACTS=/absolute/path/cni-artifacts
bash examples/nico-local/test.sh
```

The three-host stack uses 16 GiB per DPU. Generated image contexts
live under `examples/nico-local/output/`. After stack startup and before
enrollment, `authorize-stack.sh` checks the stack public key against each
DPU and installs it in the NICo DPF flavors. The library briefly stops
the NICo API to replace immutable flavors and refuses to migrate enrolled
hardware. Preparation checks the installed hooks before continuing.
The stock BFB stays unchanged. Its install hook sets up the `vm` account
and vsock SSH bridge using only the stack public key.
Before enrollment, preparation briefly stops each host while removing its
DPU's initial configuration drive, so a host reset cannot restart the DPU
during that operation. The installed BFB then owns the DPF cloud-init seed.

The acceptance workflow uses `rshim/verify.sh` to compare the control plane’s
published BFB digest with the repository pin. This checks publication only.
It then connects to each installed DPU
to check Ubuntu 24.04, 64 KiB pages, the virtio root disk, serial getty and
vsock SSH. The vendor BMC has no vmctl guest shell or proxy job journal.
DPU power cycling is outside the current board model. End-to-end validation
of provisioning, tenant traffic and restart recovery remains pending.
