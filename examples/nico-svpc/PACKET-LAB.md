# CX9 software packet lab

This is the executable datapath stage of the [NICo partition example](README.md).
NICo owns the two partition allocations. `weave-demo.py` reads their exported
REST records and applies their VNIs using stock Weave's supported OVS attachment
API. Two native modeled CX9s carry the packets between independent host VMs.

The adapter is explicit: this does not demonstrate NICo instance allocation,
DPU-agent polling, Core revision acknowledgement, BF4 firmware, DPA execution
or hardware offload. The ARM controller VMs provide the execution environment
for the BF4-side services. No BF4 BFB is required for this interface-level lab.
The second CX9 plane exists but this packet test uses plane 0. The separately
qualified Xplane fixture remains independent.

## Topology and versions

`datapath.yaml` creates four VMs on an ARM64 KVM host:

| Node | Controller | Host | Host PF MAC | Underlay | Weave overlay |
| --- | --- | --- | --- | --- | --- |
| a | nico-svpc-control-a | nico-svpc-host-a | 02:00:00:09:60:01 | 10.250.0.1/24 | 10.26.0.1/31 |
| b | nico-svpc-control-b | nico-svpc-host-b | 02:00:00:09:60:02 | 10.250.0.3/24 | 10.26.0.3/31 |

Each CX9 has paired host/ECPF functions on both planes. Each controller uses
real `ens18np0` and host representor `ens18nc1pf0`. Both are `type=system` ports
on OVS's userspace `netdev` datapath. Weave owns its isolation/VXLAN bridges;
`br-host` is the adapter's supported OVS attachment boundary.

The exercised guests use Ubuntu 24.04 ARM64, kernel 6.8.0-147-generic, DOCA
OVS 3.5.0052-1 and stock Weave v26.8.0 ARM64 manifest
`sha256:1fbe5511ad0d722f37ecc3ef87f987da0921775329e7ed7e48e0d30ac5d383a5`.
Hosts use distribution rdma-core 50 and perftest 24.01. GPU buffers are host RAM
mapped from `/dev/shm/mock-gpu.bin`, following the existing CX9 fixture.

## Prepare the dedicated fixture

Run on the ARM64 vmctl host from the vmctl-examples checkout. The installed `vm` CLI
must already have the ARM64 Ubuntu image and AAVMF firmware used by the YAML.
The device build uses the deps/vmctl-library checkout's staged native CX9 sources.
Initialize the pinned submodules first, following [source setup](../../docs/source-dependencies.md).

```bash
python3 deps/vmctl-library/scripts/stage-connectx9.py
fixture=$PWD/examples/nico-svpc
vm stack -f "$fixture/datapath.yaml" validate
vm stack -f "$fixture/datapath.yaml" up
for node in a b; do
  vm cp "$fixture/install-controller.sh" "nico-svpc-control-$node:/tmp/install-controller.sh"
  vm shell "nico-svpc-control-$node" -- sudo bash /tmp/install-controller.sh
done
```

A fresh host can exhaust the driver's initial firmware wait before the manager
has enabled it. After both controller drivers are initialized, bind any missing
host PF driver:

```bash
for node in a b; do
  vm shell "nico-svpc-host-$node" -- sudo sh -ec '
    for pci in 0000:01:00.0 0000:02:00.0; do
      if test ! -e /sys/bus/pci/devices/$pci/driver; then
        echo "$pci" > /sys/bus/pci/drivers/mlx5_core/bind
      fi
    done'
  vm shell "nico-svpc-control-$node" -- sudo devlink -j port show
done
```

The current model exposes the configured physical host MAC before the host
frontend connects. Both planes were verified with the host VM stopped; no
legacy/switchdev cycle is needed to repair cached identity. This identity does
not imply a live host or permit remote capability/counter reads while absent.

Configure each controller once:

```bash
for node in a b; do
  vm cp "$fixture/install-host.sh" "nico-svpc-host-$node:/tmp/install-host.sh"
  vm shell "nico-svpc-host-$node" -- sudo bash /tmp/install-host.sh
  vm cp "$fixture/configure-controller.sh" "nico-svpc-control-$node:/tmp/configure-controller.sh"
  vm shell "nico-svpc-control-$node" -- sudo bash /tmp/configure-controller.sh "$node"
done
```

The script checks the controller MAC before configuring it. It creates stock
Weave containers, their persistent state directories and the managed DHCP
interface. It does not replace existing containers. On an existing prepared lab,
restore its runtime networking after a reboot, then run the demo:

```bash
bash "$fixture/resume.sh"
```

This recreates volatile Weave directories, starts OVS in the tested software
mode, restores base bridges and underlay addresses, and restarts the existing
containers. It also restores DHCP's internal interface. Run it sequentially
with the packet and RDMA checks.

Both setup and resume install a systemd-networkd configuration for
`br-underlay0`, so its underlay address returns if OVS recreates the internal
interface. Earlier runtime-only addresses disappeared after an OVS restart;
Ready Weave attachments alone did not restore forwarding. After the persistent
configuration was installed, restarting OVS on both controllers preserved
forwarding and the adapted example passed all 384 WRITEs, six buffer comparisons
and the VNI capture again.

## Run with NICo's actual allocations

First run `partitions.py inspect` as documented in the main README, with a fresh
REST token on stdin. On spark4 the evidence is
`/home/dt-admin/nico-svpc-demo/evidence/partitions.json`.
Then run:

```bash
python3 "$fixture/weave-demo.py" \
  --partitions /home/dt-admin/nico-svpc-demo/evidence/partitions.json \
  --evidence /home/dt-admin/nico-svpc-demo/evidence/software
```

The script requires the exact two demo-owned, Ready partitions at one site,
with distinct VNIs in Weave's supported 1–1048575 range. It validates real host
MACs, rejects foreign attachments and conflicting networks, and tags its Weave
objects with their source NICo partition IDs. Tokens are never consumed by this
adapter or written to evidence.

The test requires five successful pings in each direction in partition A,
zero replies after moving node b to B, successful recovery, zero replies after
withdrawing b's attachment, final recovery, and recovery after restarting both
Weave flow controllers. Negative checks retain the hosts' addresses/routes and
require successful underlay pings. A `finally` handler attempts to restore each
owned attachment to A, even when the other controller is unavailable, and
reports restoration failures. Virtual networks and NICo partitions are retained.

Weave's Ready state precedes datapath convergence in the observed restoration.
Positive checks allow up to 60 seconds and save every failed attempt. This is
bounded recovery, not an assertion of immediate cutover or uninterrupted RC
connection failover. Interface errors and attachment snapshots are also saved.

Check the actual encapsulation and verified RDMA data independently, while both
attachments are restored to A:

```bash
python3 "$fixture/capture-vni.py" --vni 12006 \
  --evidence /home/dt-admin/nico-svpc-demo/evidence/software
bash "$fixture/rdma-overlay.sh" /home/dt-admin/nico-svpc-demo/evidence/rdma
```

Use the VNI returned by NICo if it differs on another deployment. The capture
requires an actual ICMP request inside that VXLAN VNI. The RDMA matrix performs
64 WRITEs × three message sizes (256, 4097, 65536 bytes) × two directions and
compares all six destination buffers. It uses the library's existing buffer
fixture and byte verifier. Run these checks sequentially with the packet demo.

## Observed boundaries and evidence

The software packet checks passed on spark4 on 2026-11-03 with NICo VNIs 12006
and 12007, including both negative cases and Weave restart. A wire capture
confirmed an ICMP request inside VXLAN VNI 12006. Retained evidence includes the
initial failed recovery attempt before the bounded convergence check was added.
All 384 overlay RDMA WRITEs passed, with six destination-buffer comparisons:
256, 4097 and 65536 bytes in both directions. This verifies the mapped host-RAM
buffers; it does not qualify real GPU DMA or live RC failover.

Enabling DOCA on the CX9 uplink failed at QUERY_HCA_CAP opcode `0x100`, opmod
`0x37`: WQE-based flow-table capabilities are unsupported. OVS set ofport `-1`
and reported failure to open the port. Global `doca_initialized=true` and
`dpdk_initialized=true` did not establish port readiness. The default scripts
therefore use the tested software path; they do not fabricate HWS capabilities.
The rebuilt package reproduced the same query failure on the spare second
plane; the probe restored software mode afterward.

The rebuilt package also exposes paired-host Ethernet vport statistics to
stock representor polling. Reads use the authenticated host observation and
reject remote clears, foreign selectors and absent hosts. RDMA-specific vport
counters are not implemented by this change. Snapshot version 5 is 2936 bytes;
use matching packages on host and controller.

The packet and 384-WRITE matrix passed again after deploying package
`d4597475b43b00974e3d468724b9e8f562b3c4ff3254bc82c4403bfd3e536677`.
Controller-before-host identity checks passed for both planes. Focused codec,
model and peer tests passed, including the CX9 model/peer race checks.

Earlier packages let Weave cache a zero host MAC at startup. The physical
identity fix removes that boot-order dependency.
The DHCP daemon must explicitly manage `nic0`, and that interface must exist
and be up. Merely receiving a Ready virtual network is insufficient.

Remote evidence is under `/home/dt-admin/nico-svpc-demo/evidence` on spark4.
Local copies are under `/home/awrenn/tmp/nico-svpc-demo/evidence`.
Job logs are `/home/awrenn/.local/state/codex-tmux/nico-svpc-*.log`.

After preserving evidence, teardown only these four VMs with
`vm stack -f "$fixture/datapath.yaml" down`. This does not delete NICo partitions.
Full NICo onboarding, instance attachment delivery, acknowledgement and
reconciliation remain the next integration stage described in the main README.
