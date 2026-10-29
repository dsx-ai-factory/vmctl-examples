<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: Apache-2.0
-->

# DPF lab

This native ARM64 example uses the merged RShim device and DPF 26.4 HostAgent
to install the unchanged NVIDIA BFB onto two virtual DPUs. The URL and SHA256
are pinned in [stock-bfb.json](../rshim/stock-bfb.json). DPF downloads the
bundle; the example verifies its bytes before creating DPUs.

The BFB supplies the installer, Ubuntu 24.04 OS, 64 KiB kernel and NVIDIA
userspace. A separate DPUFlavor configures the virtual board's virtio disk,
networking and serial console. Physical ATF/UEFI, NIC, BMC and CEC firmware
updates are disabled; this example does not flash or emulate those firmware
images. Its networking profile uses kernel OVS and the example CNI adapter.
NICo's separate stock profile retains vendor DOCA OVS/HBN/CNI.

The host VMs enable `virt,iommu=smmuv3`. RShim runs in DPF's DMS container,
so the image builder layers the pinned core DMA-enabled daemon onto the matching
released HostAgent image. A derivative operator changes only its DMS image
reference; all other release defaults remain intact. The source revision,
patch and helper must come from the matching core checkout through the
[source workspace](../../docs/source-dependencies.md).
The node image loads CUSE and VFIO at boot; the RShim container does not need
its own copy of the host kernel's module files.

DMA is conditional on device negotiation and a usable guest VFIO/IOMMU group.
The RShim function keeps its existing multifunction address beside mlx5 for
HostAgent discovery. With the current PCI topology, Linux is expected to group
both functions together, preventing VFIO ownership while mlx5 is active. This
example therefore expects FIFO fallback until RShim can be isolated without
breaking HostAgent discovery. The workflow never unbinds the active mlx5 sibling.
This grouping conclusion comes from the topology and driver rules; it has not
yet been measured in a full DPF run. Earlier provisioning results below do not
validate DMA activation or throughput.
The collected `worker*-dms.log` files include the RShim container's
`vmctl-dma enabled` and `vmctl-dma boot-close` records. Require `mode=dma` and
nonzero chunk/byte counts when claiming DMA use; `mode=fifo` records fallback.

The stack has six VMs: management, DPU control plane, two hosts and two DPUs.
Allow at least 64 GiB guest RAM plus host/build overhead, native ARM64 KVM,
and the installed `vm` client matching its user daemon. The core dependency
must include the RShim feature from [PR #274](https://github.com/NVIDIA-dev/vmctl/pull/274)
and startup/recovery fixes from [PR #284](https://github.com/NVIDIA-dev/vmctl/pull/284).
The library must include its native mlx5 bridge fix (PR #9).
These dependencies are pinned by this checkout. Build and operate from
the composed workspace:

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

The test-image archive includes the registry, API-forwarder and patched DMS/operator images; rebuild
older archives with `test-configs/build-images.sh` if configuration reports a
missing image. Registry startup uses the imported image, and the forwarder
uses its imported image under the lab-registry reference. See
[image preparation](test-configs/README.md).
Configuration imports the exact DMS image on both worker hosts before selecting
the derivative operator. DMS keeps `IfNotPresent`, so its initial startup does
not require a worker-side registry certificate change or public pull.

New registry certificates last 365 days. Reconfiguration validates and reuses
the existing certificate/key pair; it rejects invalid pairs or certificates
expiring within 24 hours. Restore the correct pair or recreate the disposable
lab and DPU flavor. Automatic trust rotation would invalidate the certificate
already embedded in installed DPUs, so configuration leaves that trust intact.

`bootstrap.sh` inspects both DPUs before preparing their initial configuration
drives. A rerun leaves running DPUs without a configuration drive untouched.
Stopped targets are started, including when an earlier attempt detached the
drive but failed to restart the target. Run bootstrap before provisioning.

`provision.sh` creates the example DPUSet, handles DPF's external reboot
requests, waits for both DPUs to reach Ready, and checks the installed OS
through RShim serial login. It records the before/after boot IDs. Installation
must actually complete; a successful boot-stream transfer alone is insufficient.

For the upstream current-release acceptance cases, use `run-core.sh` **instead
of** `provision.sh` on a fresh configured stack:

```sh
bash examples/dpf/run-core.sh /absolute/path/dpf-runner all /absolute/path/reboot-evidence
```

That runs the SR-IOV plugin and Kubernetes API propagation cases, the two bad
service/chain configuration cases, and their deployment-readiness prerequisite.
The cross-release DMS upgrade case from the core device suite is separate and
is not included in this example runner.

Collect evidence before teardown, including after a failure:

```sh
bash examples/dpf/collect.sh /absolute/path/dpf-evidence
bash examples/dpf/down.sh
```

`down.sh` requests graceful teardown and forwards additional CLI arguments.
If teardown reports that forced removal is required, collect diagnostics first
and explicitly run `bash examples/dpf/down.sh --force`.

For interactive recovery, enter `vm shell dpf-stock-host-1`, then run
`sudo screen /dev/rshim0/console` (install `screen` in that host if needed).
Log in as `rshimdebug` with password `rshim-disposable-test`. These are public
disposable-lab credentials with sudo access. Detach with Ctrl-A, D. The DPU
needs neither SSH nor working networking. Close other readers of its serial
console first. Host 2 reaches DPU 2 in the same way.

The DPUSet provisioning workflow was validated before its promotion to the main
example on native ARM64 KVM with this checkout's pinned bundle and dependencies:
both DPUs reached Ready, both
external reboots were verified, and cloud-init completion and recovery login
were checked through each RShim serial console. This run does not cover the
optional upstream acceptance cases in `run-core.sh`.

See [validation](VALIDATION.md) for the scope of the live results and local checks,
and [upstream tests](test-configs/README.md) for runner and image preparation.
