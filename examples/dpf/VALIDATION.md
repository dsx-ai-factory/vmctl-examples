<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# DPF validation

The main DPF example installs the checksum-pinned NVIDIA BFB through HostAgent
and RShim. The six-VM topology uses native ARM64 KVM, two host/DPU pairs and
separate management and DPU control planes. The stock BFB replaces the initial
DPU disk contents; configuration outside the bundle supplies the virtual-board
networking, virtio storage and serial recovery setup.

## Live results

The provisioning run completed before this workflow moved from the former
`rshim/` directory to the main example:

- Both DPUs installed the unchanged vendor BFB and reached DPF Ready.
- External reboot handling verified actual host and DPU boots before acknowledgment.
- Installed Ubuntu, the 64 KiB kernel, virtio root storage and cloud-init were checked.
- Authenticated RShim serial login and boot-ID matching passed on both DPUs.
- All six test VMs were removed after collection.

The current profile was provisioned again on Spark5 on November 5, 2026, as
described below. These results do not qualify the optional upstream cases in
`run-core.sh`, cross-release DMS upgrades,
physical firmware flashing, RDMA traffic or hardware performance. The DPF
networking setup uses kernel OVS and the example CNI adapter; NICo's separate
DOCA/HBN workflow has its own validation status.

## Spark5 performance comparison, November 5, 2026

The unchanged `examples/dpf/vm.yaml` and kernel OVS flavor were deployed as
`dpf-stock`. Bootstrap, configuration and provisioning passed, including both
verified external reboots and authenticated RShim checks of the installed OS.
Both DPUs reached DPF Ready and Kubernetes Ready. The earlier `dpf-doca` stack
was stopped before this test. Both stacks were subsequently left running after
the [routed DOCA comparison](../dpf-doca/VALIDATION.md#routed-qualification-after-fixes).

Both examples used identical VM image hashes, CPU/RAM allocations, native
device package digests, stock BFB and DPF release. Core was
`a360c051346e150c54ee8e8b02bb9a71bf527a16`; library was
`5406eec66e671322d704f7109e2ee1e1cfc42861` plus the counter-capacity fix described
in [DOCA validation](../dpf-doca/VALIDATION.md). The prepared VM images and
HostAgent container archive were reused from that run. Cached kube-proxy and
DPF system images were imported into the DPUs to avoid transient public-registry
connection resets.

Both DPUs reported `br-sfc` datapath `system`, `doca-init=false` and
`hw-offload=false`. Ports `p0`, `p1` and `pf0hpf` were type `system`, with
positive ofports and empty errors. For the test, `pf0hpf` was added to `br-sfc`
as a kernel port before applying [the shared passthrough chain](../dpf-doca/iperf.yaml).
DPF 26.4 otherwise creates a new PF service-interface port as DPDK; it preserves
an existing port on the same bridge. DPF owned the interface metadata and
forwarding rules, and both service interfaces and the chain reached Ready.

The test used `ens25f0np0` on each host, MTU 1500 and addresses
`192.0.2.1/24` / `192.0.2.2/24`. Four pings passed without loss. One iperf3 TCP
stream ran for 20 seconds forward and 30 seconds reverse, matching the DOCA run.
Receiver throughput was:

| Direction | Kernel OVS | DOCA OVS | DOCA / kernel |
| --- | ---: | ---: | ---: |
| Host 1 → host 2, 20 s | 400.6 Mbit/s | 977.6 Mbit/s | 2.44× |
| Host 2 → host 1, 30 s | 392.4 Mbit/s | 1,356.9 Mbit/s | 3.46× |

Sender retransmissions were 515 forward and 392 reverse for kernel OVS, versus
125 and 721 for DOCA OVS. Kernel flow dumps showed `dp:ovs`, no offloaded flows,
and increasing packet/byte counters for the endpoint MAC pair. Kernel OVS
wildcards the IPv4 addresses and TCP fields for this L2 chain. An initial run
was aborted because the capture checker expected DOCA's more detailed flow
format; that incomplete run is excluded from the table. The corrected checker
verified advancing counters for the same kernel flow IDs in both directions.

These are single-run measurements of the two emulated configurations on Spark5,
not physical BlueField throughput or a statistically established speedup.
Some ancillary pods were still retrying public image downloads during the
baseline measurements. Their exact CoreDNS, IPAM and node-problem-detector
images were subsequently imported from working lab caches.
After recovery, all 22 pods in the DPU cluster passed their Ready checks.
The temporary iperf server was stopped after testing. The chain and host test
addresses remain configured.

Evidence is in `/home/dt-admin/dpf-stock-artifacts/`, including
`matched-vm-inputs.json`, `iperf-kernel-{forward,reverse}.json`, flow dumps and
`comparison.json`. Commands run from `/home/dt-admin/dpf-doca` select the shared
lab state `/home/dt-admin/dpf-doca-state` through its `.vm.cfg`.
Open [dpf-stock in Vis](http://spark5-shared:8787/?editor=&stack=fa34f7c9d9e47278).

## Local checks

Run from the composed source workspace with Python and PyYAML installed:

```sh
./source-workspace bash
bash examples/dpf/tests/build-workflow/test.sh
bash examples/dpf/tests/provisioning/test.sh
```

The build tests use a mock `vm` command and check staged inputs, cache behavior
and host/daemon preflight. Provisioning tests exercise safe bootstrap reruns,
external reboot verification and transient read retries, helper cleanup, report
selection, certificate preservation, registry image staging, serial handling,
platform configuration, network helpers and evidence collection without creating VMs.

After review fixes on October 27, 2026, all 10 build/daemon tests passed. The
provisioning suite passed 104 tests; its Linux Netplan test was skipped on macOS.
The skipped test subsequently passed on native ARM64 EC2 using the exact files
from `c8c5b8d`, Python 3.12.3 and Netplan 1.1.2: one test, zero skips or failures.
It verifies bridge membership and MTU preservation using `netplan generate`
against a temporary root, without applying host networking or rebooting a VM.

All 15 NICo stock-profile regressions passed. The BMC proxy tests passed with
Go's race detector, including identical-request retries after failure/BMC recovery
and shutdown serialization. Shared BFB checksum and host/daemon checks also passed
on Python 3.9. Workspace, catalog and script syntax checks passed.

For live provisioning, follow the [main workflow](README.md), collect evidence
with `collect.sh`, and always remove the stack with `down.sh`, including after
failures. See [upstream test scope](test-configs/RESULTS.md) before interpreting
an optional acceptance run.
