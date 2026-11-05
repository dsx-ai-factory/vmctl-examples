<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: MIT
-->

# DPF with DOCA OVS

This native ARM64 example copies the DPF lab and uses DPF 26.4 HostAgent
to install the unchanged NVIDIA BFB onto two virtual DPUs. The URL and SHA256
are pinned in [stock-bfb.json](../rshim/stock-bfb.json). DPF downloads the
bundle; the example verifies its bytes before creating DPUs.

The BFB supplies the installer, Ubuntu 24.04 OS, 64 KiB kernel and NVIDIA
userspace. A separate DPUFlavor configures the virtual board's virtio disk,
networking and serial console. Physical ATF/UEFI, NIC, BMC and CEC firmware
updates are disabled; this example does not flash or emulate those firmware
images. OVS stays enabled. This profile selects vendor DOCA OVS with a userspace
`netdev` datapath, DPDK uplinks and the unchanged vendor OVS CNI. The pinned
mlx5 device includes the shared `docaflow` packet-action library. DPF owns
service interfaces and service chains; this example does not run a separate
direct-SDK forwarding application.

The original `examples/dpf` profile remains the kernel OVS baseline. Both use
six VMs, the same images, stock BFB and provisioning process. This profile uses
separate `dpf-doca-*` machine and network names. Image tags remain shared so
unchanged images use the normal build cache. DOCA's uplink MTU is 9100, leaving
room for its metadata within the modeled 9216-byte wire limit.

Core is pinned to `a360c051346e150c54ee8e8b02bb9a71bf527a16` for its RShim
DMA guest build inputs. Library is pinned to
`9effdb5a5a70dd3a468196b2c4a1118fa36bc7c4`, including the shared `docaflow`
module, inline TTL SET support, compiled rewrite transactions and counter-capacity
fix. Its 65,536 counters allow the kernel's existing 128 counters and DOCA's
minimum 32,768-counter pool to coexist. See the
[routed qualification](VALIDATION.md#routed-qualification-after-fixes) for the
measured execution paths and software controls.
The initializer reserves at least 1 GiB of hugepages using the running kernel's
actual hugepage size; CT offload is disabled and the OVS flow limit is 128 for
this emulator qualification. These are test settings, not production sizing.

The host VMs enable `virt,iommu=smmuv3`. RShim runs in DPF's DMS container,
so the image builder layers the pinned core DMA-enabled daemon onto the matching
released HostAgent image. A derivative operator changes only its DMS image
reference; all other release defaults remain intact. The source revision,
patch and helper must come from the matching core checkout through the
[source workspace](../../docs/source-dependencies.md).
The node image loads CUSE and VFIO at boot; the RShim container does not need
its own copy of the host kernel's module files.
The daemon builds in a pinned Ubuntu 24.04 stage against the released image's
FUSE 2 ABI. Its runtime keeps the vendor package set intact, and the image build
checks that the replacement daemon starts with those libraries.

DMA is conditional on device negotiation and a usable guest VFIO/IOMMU group.
The RShim function keeps its existing multifunction address beside mlx5 for
HostAgent discovery. With the current PCI topology, Linux is expected to group
both functions together, preventing VFIO ownership while mlx5 is active. This
example therefore expects FIFO fallback until RShim can be isolated without
breaking HostAgent discovery. The workflow never unbinds the active mlx5 sibling.
The 2026-11-05 Spark5 run confirmed FIFO fallback on both hosts, with
`vfio-backend` status `-95`. Both BFB transfers completed with error zero and
both DPUs reached Ready. This validates provisioning through FIFO, not DMA
activation or throughput. RShim boot transport is separate from DOCA packet
forwarding.
The collected `worker*-dms.log` files include the RShim container's
`vmctl-dma enabled` and `vmctl-dma boot-close` records. Require `mode=dma` and
nonzero chunk/byte counts when claiming DMA use; `mode=fifo` records fallback.

The stack has six VMs: management, DPU control plane, two hosts and two DPUs.
Allow at least 64 GiB guest RAM plus host/build overhead, native ARM64 KVM,
and the installed `vm` client matching its user daemon. The core dependency
must include the RShim feature from [PR #274](https://github.com/NVIDIA-dev/vmctl/pull/274)
and startup/recovery fixes from [PR #284](https://github.com/NVIDIA-dev/vmctl/pull/284).
The library must include its native mlx5 bridge fix (PR #9).
The core and library revisions, including the fixes described above, are pinned
by this checkout. Build and operate from the composed workspace:

```sh
git submodule update --init --recursive
./source-workspace bash
bash examples/dpf-doca/build.sh
bash examples/dpf-doca/test-configs/build-runner.sh /absolute/path/dpf-runner
bash examples/dpf-doca/test-configs/build-images.sh /absolute/path/dpf-runner /absolute/path/dpf-images
bash examples/dpf-doca/up.sh
bash examples/dpf-doca/bootstrap.sh
bash examples/dpf-doca/configure.sh /absolute/path/dpf-images
bash examples/dpf-doca/provision.sh /absolute/path/reboot-evidence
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
bash examples/dpf-doca/run-core.sh /absolute/path/dpf-runner all /absolute/path/reboot-evidence
```

That runs the SR-IOV plugin and Kubernetes API propagation cases, the two bad
service/chain configuration cases, and their deployment-readiness prerequisite.
The cross-release DMS upgrade case from the core device suite is separate and
is not included in this example runner.

Collect evidence before teardown, including after a failure:

```sh
bash examples/dpf-doca/collect.sh /absolute/path/dpf-evidence
bash examples/dpf-doca/down.sh
```

`down.sh` requests graceful teardown and forwards additional CLI arguments.
If teardown reports that forced removal is required, collect diagnostics first
and explicitly run `bash examples/dpf-doca/down.sh --force`.

For interactive recovery, enter `vm shell dpf-doca-host-1`, then run
`sudo screen /dev/rshim0/console` (install `screen` in that host if needed).
Log in as `rshimdebug` with password `rshim-disposable-test`. These are public
disposable-lab credentials with sudo access. Detach with Ctrl-A, D. The DPU
needs neither SSH nor working networking. Close other readers of its serial
console first. Host 2 reaches DPU 2 in the same way.

The original DPF profile's provisioning results do not qualify this DOCA
variant. See `VALIDATION.md` for its actual results. `doca-init=true` alone is
not proof of offload: require native ports with positive ofports and no errors,
and matching `offloaded:yes, dp:doca` flows with advancing packet counters during
traffic. The passthrough commands below exercise output-only offload and do **not**
exercise the shared `docaflow` rewrite executor. To qualify that code, route
between separate host subnets with MAC replacement and TTL decrement on both
DPUs. Require matching TCP rewrite flows, advancing `rewrite_transactions`
counters, and correct received headers/checksums. The
[routed qualification](VALIDATION.md#routed-qualification-after-fixes) records
this test and its software controls.

After provisioning, `iperf.yaml` creates DPF's passthrough service chain between
each DPU's host representor (`pf0hpf`) and uplink (`p0`). Apply it from the
composed workspace and wait for readiness:

```sh
vm cp examples/dpf-doca/iperf.yaml dpf-doca-management:/tmp/dpf-doca-iperf.yaml
vm shell dpf-doca-management -- sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf apply -f /tmp/dpf-doca-iperf.yaml
vm shell dpf-doca-management -- sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf -n dpf-operator-system wait --for=condition=Ready --timeout=300s dpuserviceinterface/p0 dpuserviceinterface/pf0hpf dpuservicechain/iperf-passthrough
vm shell dpf-doca-host-1 -- sudo ip link set ens25f0np0 mtu 1500 up
vm shell dpf-doca-host-1 -- sudo ip address replace 192.0.2.1/24 dev ens25f0np0
vm shell dpf-doca-host-2 -- sudo ip link set ens25f0np0 mtu 1500 up
vm shell dpf-doca-host-2 -- sudo ip address replace 192.0.2.2/24 dev ens25f0np0
```

Run the server in one terminal and the client in another:

```sh
vm shell dpf-doca-host-2 -- iperf3 -s -B 192.0.2.2
vm shell dpf-doca-host-1 -- iperf3 -c 192.0.2.2 -B 192.0.2.1 -t 20
```

Add `-R` to the client command to reverse traffic. Stop the server with Ctrl-C
when finished. During traffic, run `sudo ovs-appctl dpctl/dump-flows -m` on
each DPU and compare successive TCP flow counters. The original kernel OVS
example provides a separate baseline. The measured comparison is recorded in
[initial validation](../dpf/VALIDATION.md); those passthrough results are
single runs in the emulator. The later routed comparison uses three runs in
each direction and checks the execution path for every run.

See [validation](VALIDATION.md) for the scope of the live results and local checks,
and [upstream tests](test-configs/README.md) for runner and image preparation.
