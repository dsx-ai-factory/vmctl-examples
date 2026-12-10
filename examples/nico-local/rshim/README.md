<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: MIT
-->

# NICo with a stock BFB

The NICo example installs the checksum-pinned [NVIDIA BFB](../../rshim/stock-bfb.json)
through the stock BF-26.04-8 BMC on native ARM64 KVM.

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

Each stock DPU BMC controls a USB RShim device attached to its DPU.
Its writable flash overlay enables the vendor daemon and batches downloads
to the boot endpoint in 128 KiB writes. The DPU BMC, DPU and compute host
share one board power controller, managed by the host BMC.

The vendor BFB is stored unchanged in the existing NICo artifact service. The
separate DPUFlavor supplies virtio disk support and virtual-board configuration,
preserving NICo's native DOCA OVS, HBN and stock OVS CNI selection. Physical
firmware flashing is disabled. Firmware-inventory checks still describe the
modeled BMC contract; they do not prove that a physical firmware image ran.
The stock profile takes its modeled UEFI and BSP versions from the BFB's
declared inventory, recorded alongside its checksum in `stock-bfb.json`.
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
export NICO_LOCAL_DPU_BMC_FIRMWARE=/absolute/path/to/BF-26.04-8.fwpkg
bash examples/nico-local/test.sh
```

The three-host stack uses 16 GiB per DPU in this mode. Generated image contexts
live under `examples/nico-local/output/`; source and public-key inputs are
staged before image construction. The managed public key and vsock SSH bridge
keep `vm shell` available after the BFB replaces the disk. No private key is
embedded in the DPU flavor.
Before enrollment, preparation briefly stops each host while removing its
DPU's initial configuration drive, so a host reset cannot restart the DPU
during that operation. The installed BFB then owns the DPF cloud-init seed.

`rshim/verify.sh` checks the installed Ubuntu version, 64 KiB page size,
virtio root disk and recovery services. The power test issues Redfish
`FullPowerCycle` on the host BMC and checks the three target VM generations.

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
