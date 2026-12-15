<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: MIT
-->

# NICo with a stock BFB

Set `NICO_LOCAL_BFB_MODE=stock-rshim` to replace the repository-built DPU OS
bundle with the checksum-pinned [NVIDIA BFB](../../rshim/stock-bfb.json).
The default `repository` mode retains the existing workflow. This profile
requires native ARM64 KVM, the merged core RShim implementation, and the
startup/recovery fixes in [vmctl PR #284](https://github.com/NVIDIA-dev/vmctl/pull/284).
The direct core dependency pins that fix for validation.

The stock profile requires the mlx5 shared forwarding database support from
[vmctl-library #100](https://github.com/NVIDIA-dev/vmctl-library/pull/100).
After both physical functions enter switchdev mode, the network service enables
`esw_multiport` on the primary function. The setting applies to both ports.
A failed activation fails the service before the DPU agent starts.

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

RShim is a native emulated PCI device attached to the existing DPU BMC VM.
QEMU loads the device implementation; this profile adds no RShim VM. The
`nico-local-dpf/bmc-rshim` image is the BMC's disk image with NVIDIA's RShim
daemon, `bfb-install`, and the Redfish integration installed. The daemon runs
inside the BMC and exposes the attached device through `/dev/rshim0`.

The image builds the pinned upstream daemon with the library's DMA extension
from `devices/rshim/guest/`; the released, checksum-verified package still
supplies `bfb-install`. Source revision, transformation and build helper are copied into
the image context before cache lookup, and compilation runs inside the image
recipe. This requires matching library and core checkouts; see the
[development source override](../../../docs/source-dependencies.md).

Only DPU BMCs with a RShim host attachment enable `virt,iommu=smmuv3`. The
daemon negotiates DMA when the emulated device and guest VFIO/IOMMU support it,
and preserves the regular register path on hardware or when DMA is unavailable.
The existing Redfish task, BFB verification and console flows stay in place.
DMA throughput and full NICo qualification require a new live run; earlier
results below do not establish that the DMA path was active.
The BMC service journal records `vmctl-dma enabled` after negotiation and
`vmctl-dma boot-close mode=dma` with chunk/byte counts after a DMA transfer.
`mode=fifo` records fallback; neither message replaces the installed-OS checks.

NICo retains its Redfish provisioning and zero-trust DPU ownership. Each
virtual DPU BMC receives the RShim host function; its paired DPU receives the
chip connection and a private tmfifo network. On DPF's Redfish SimpleUpdate,
the BMC verifies the selected BFB's SHA256 and passes the original BFB and
DPF-generated `bf.cfg` to NVIDIA's `bfb-install`. It marks the Redfish task
complete only after the installed OS reports `DPU is ready`. Cancellation,
checksum failures and interrupted BMC jobs fail the task.
The BMC keeps its task journal inside the guest; vmctl's existing database
continues to own the boot media and its association with the target VM.

The vendor BFB is stored unchanged in the existing NICo artifact service. The
separate DPUFlavor supplies virtio disk support and virtual-board configuration,
preserving NICo's native DOCA OVS, HBN and stock OVS CNI selection. Physical
firmware flashing is disabled. Firmware-inventory checks still describe the
modeled BMC contract; they do not prove that a physical firmware image ran.
The stock profile takes its modeled UEFI and BSP versions from the BFB's
declared inventory, recorded alongside its checksum in `stock-bfb.json`.
The repository image keeps its separate firmware tuple. `verify-firmware.sh`
selects the expected tuple from the rendered stack's BMC image.
The platform setup is compressed in the flavor to fit DPF's 128 KiB `bf.cfg`
limit. The installation hook decompresses it with the installed Ubuntu's
`gzip`, because the BFB installer initramfs does not provide that command.

From the repository root, enter the composed workspace and follow the normal
NICo workflow:

```sh
git submodule update --init --recursive
./source-workspace bash
bash library/nico/lab/build/cni-image/export-stock.sh /absolute/path/cni-artifacts
export NICO_LOCAL_OVS_CNI_ARTIFACTS=/absolute/path/cni-artifacts
export NICO_LOCAL_BFB_MODE=stock-rshim
bash examples/nico-local/test.sh
```

The three-host stack uses 16 GiB per DPU in this mode. Generated image contexts
live under `examples/nico-local/output/`. After the stack starts, preparation
reads the management public key from each DPU VM and checks that they agree.
It configures the live DPF flavors with that key and verifies their install
hooks before enrollment. The BFB installer writes the key for the `vm` user
and enables the vsock SSH bridge so `vm shell` can reach the installed OS.

Before enrollment, preparation briefly stops each host while removing its
DPU's initial configuration drive, so a host reset cannot restart the DPU
during that operation. The installed BFB then owns the DPF cloud-init seed.

`test.sh` includes `rshim/verify.sh`, which checks each BMC's installation result
and BFB digest, then verifies the installed Ubuntu version, 64 KiB page size,
virtio root disk and recovery services. It logs in through each BMC's RShim
console, waits for cloud-init, and checks the boot ID against the paired DPU.
The existing DPF, tenant, power-control and restart checks remain required.
Native ARM64 runs have validated image builds, stock-BFB publication, installation
of the unchanged BFB, and automatic reboots on all three DPUs. Standalone RShim
checks passed Ubuntu 24.04.4, the 64 KiB BlueField kernel, virtio root disk,
cloud-init, and serial login with matching boot IDs.

The October 26 rerun cleared both original blockers: the modeled UEFI/BSP tuple
passed in all six BMC views, and DevX completion-queue creation and native OVS
initialization succeeded for all six modeled ports across three DPUs.
Kubernetes startup then exposed missing DHCP on the additional virtio management
interface. The stock flavor now restores its default route while keeping DNS on
the OOB site resolver, which resolves NICo's `.forge` names and public registries.
Tests of the installation hook for two through seven hosts and offline Linux
netplan generation pass. Recorded DHCP and DNS interventions on the retained lab
restored registry access and HBN readiness on all three DPUs. A later installed-disk
boot stalled on DPU3 after dracut pre-pivot; one recorded forced restart recovered
it, but its cause remains unresolved. CNI timeouts while OVS applies network
changes are expected: the CNI retries until the changes complete. These retries
are not a blocker and require no further investigation.

The first diagnostic run was stopped and all VMs removed. The next run confirmed
firmware acceptance, all six native completion queues, and management DHCP,
default routes and internal/public DNS on all three DPUs without intervention.
The later boot stall has recurred on DPU1 and DPU2 after NICo platform setup
requests a force restart: the root device is found, but its filesystem check stops
before the root filesystem mounts. DPU3 completed the same restart sequence. The
cause remains unconfirmed; the evidence does not establish a core vmctl boot-media
defect. A subsequent recorded restart recovered DPU1, but recovery is not a fix.
Further boot-logging attempts are diagnostic and do not establish a clean pass.
The run ended with exit status 1 at the service-readiness deadline. Cleanup
removed all 14 test VMs, including the temporary boot-logging configuration;
all 2,771 frozen source files remained unchanged. Full qualification, including
tenant traffic, power control and restart recovery, remains pending.

For recovery, enter `vm shell nico-local-dpf-dpu-bmc-1`, then run
`sudo screen /dev/rshim0/console` (install `screen` if needed). The public lab
login is `rshimdebug` / `rshim-disposable-test`, with sudo access. Detach with
Ctrl-A, D. DPU SSH and networking are not required. Close other serial readers
before attaching. Substitute BMC 2 or 3 to reach the other DPUs.

Collect the normal NICo diagnostics and remove the stack when finished:

```sh
bash examples/nico-local/down.sh
```
