<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->
# Nico-managed ASTRA checkpoint

These assets record the retained Spark4 BF4/CX9 lab qualified on 2026-11-09.
They supplement the Nico lab; they are not yet a cold-install replacement for
`../run.sh`. The generic lab renderer still describes the earlier mlx5 topology.
Do not apply it over this retained fleet expecting it to preserve the ASTRA layout.

## Topology and placement

Each of two tenant hosts and its DPU share eight four-plane CX9 boards. Each DPU
has 32 CX9 PCI functions, all in domain zero; BF4 occupies bus `03`. The CX9 buses
are `01`, `02`, `04`, `05`, `07`, `08`, `09`, and `0a`. `placement-nics.json` records
all 32 expected interfaces for each host, including the DPU serial, group,
physical port and underlay allocation. Only plane zero reserves each card's IP.
Keep the host's existing primary BF4 boot interface when adding these entries
through Nico's expected-machine API.

Requires the configurable placement and per-device Weave underlay changes in
[Nico fork MR #1](https://github.com/acwrenn-nv/infra-controller/pull/1), and the
BF4/CX9 devices in [library MR #43](https://github.com/NVIDIA/vmctl-library/pull/43)
plus its SF pause-read and bounded-logging fixes. Image hashes in
`qualification.json` identify the tested local builds, not public registry images
or a claim that the MR head was rebuilt and deployed.

## Fabric correction

`fabric.yaml` defines two ARM64/KVM routers, each with a management NIC and 32
fabric NICs. It retains the lab's Ubuntu image reference; pin a built image before
claiming a reproducible cold deployment. It requires the expanded vmctl NIC-slot
support and AAVMF at the manifest path.

`configure-fabric.py HALF` runs as root inside the corresponding router, with
Python 3, PyYAML, netplan, iproute2 and systemd available. HALF is 0 or 1. It writes
netplan and installs `nico-astra-plane-routing.service`. The service creates four
routing namespaces, moves the fabric interfaces into their respective plane,
and configures /31 gateways and forwarding. Each router covers four cards per
host; cross-router/card connectivity is not part of the paired tests below.

Never bridge the four planes of a card together. Flooding an ARP request back
through another plane causes OVS to learn its own underlay MAC externally and
drop replies. Give each card's gateway the same MAC in all four isolated planes:
xPlane may select a different egress plane from the one used for ARP resolution.
The script does both. The namespace configuration was exercised live; this
packaged bootstrap has not passed a fresh router reboot/cold-deployment test.

## DPF and boot configuration

The run used official DPF v26.8.0 and
`bf4-os-doca-bundle-3.3.0-1000_26.01_ubuntu-24.04_64k` BFB. Vendor agents and
controllers were not patched. Local configuration needed:

- 9216-byte BF4 uplink service MTUs and representors; tenant interfaces remain
  1500. `uplink-mtu.patch.json` is the guarded JSON patch used on the
  `nico-bf4-astra` DPUDeployment. It deliberately rejects unexpected input.
- 4096 two-MiB hugepages per DPU (8 GiB); 24 GiB RAM per DPU, 8 GiB per tenant,
  and 32 GiB for the controller. Controller provisioning limits were raised to
  4 GiB. Check aggregate host capacity before allocating the fleet: Spark4 needed
  additional temporary swap during installation. The example does not add swap.
- DHCP's PXE server address, working HTTP boot/media lifecycle, DPF seed
  configuration, registry trust and DPU management routes.
- Nico's image disk stays `/dev/sda`. The lab's host firmware installer explicitly
  translates it to `/dev/vda`; changing Nico's selection to `/dev/vda` is rejected.
- Supported Nico service-sync release after service-chain updates; do not force
  readiness, finalizers or database state.

The adjacent BMC patches preserve the reviewed mock-side chassis management and
Redfish cage-name changes. They are review artifacts against the staged mock
source and depend on earlier mock inventory/power/media work; they are not an
independently applicable upstream patch stack. The local proxy certificate changes are not included in this MR. Integrating the BMC adapter build and removing those
staged-source dependencies remains necessary for cold provisioning.

## Retained-lab probes

With `vm` available on the VM host and managed shells working on both installed
tenants, run from the workstation:

```sh
NICO_ASTRA_VM_HOST=spark4 python3 examples/nico-local/astra/verify-traffic.py
NICO_ASTRA_VM_HOST=spark4 python3 examples/nico-local/astra/verify-steady.py
```

The probes use `nico-local-dpf-host-1` and `nico-local-dpf-host-2`, match the MACs
and addresses in the qualified fixture, and require its native Weave DHCP leases.
They do not create attachments, force addresses or add forwarding rules. The
traffic probe starts temporary HTTP listeners on port 18081 and removes its
listeners on exit. Run it serially; it owns those unit names. The steady probe
requires all 48 full-MTU pings to succeed after ARP convergence.

All eight pairs passed bidirectional HTTP and ICMP. A separate steady check
passed 48/48 full-MTU pings with no loss. The BF4 tenant path also passed
bidirectional HTTP and full-MTU ping using `../verify-tenant.sh`. These are custom
functional probes, not a rerun of the [upstream Weave suite](../../weave/README.md).

## RDMA WRITE checkpoint and remaining gaps

The later `parser-fields-20261109` build passed 48 payload comparisons covering
3,072 RDMA WRITEs: eight rails, both directions, 256/4097/65536-byte messages,
and 64 iterations per case. The same run passed CX9 and BF4 HTTP/full-MTU ICMP.
`qualification.json` records those local device digests. The library source pin
now includes the parser/allocation changes plus the merge from main; that merged
head has passed local tests but has not been deployed to this fleet.

Run the packaged probe **on Spark4**, from a checkout with the library dependency
initialized, against the already provisioned tenants:

```sh
python3 examples/nico-local/astra/verify-rdma.py --output /tmp/nico-astra-rdma-proof
```

This requires the lab's existing `/opt/nico-test-perftest/run` executable on both
tenants: the ARM64 `ib_write_bw` bundle with mmap and payload-file support. The
probe does not install it. Device indices, GID index 1 and DHCP destinations are
specific to this retained fixture. Run serially; it owns the named temporary
buffers and pattern files. Logs and proof buffers remain in the output directory.
The payload verifier comes from the pinned library's CX9 RDMA tests. This
packaged runner has only local syntax/help validation; the original runner was
used for the reported physical-lab execution.

Eight sequential five-second 64-KiB WRITE samples averaged 65.19 Mbit/s with one
QP. This is not eight concurrent rails or aggregate bandwidth. The physical
300-Gbit/s requirement failed, as accepted for emulation; no causal speedup is
established by this single pass. A later, excluded refill experiment passed the
same payload checks but demonstrated no throughput gain.

Recovery required devlink corrections for duplicate SF MACs, a Weave pod restart
and DHCP renewal. The durable fix remains unresolved. All 34 DPU cluster pods
were Ready afterward; DPF still reported OperationalReady false with older
noncritical pod warnings. HBN retained a temporary primary-uplink preference.

Third-host isolation, ACLs, GPU direct memory, RDMA READ/SEND/atomics and BF4
secondary-uplink redundancy remain unqualified. The generic renderer, BMC build
integration and clean provisioning workflow still need work before this is a
reproducible fresh-deployment example. No upstream physical suite rerun is claimed.
