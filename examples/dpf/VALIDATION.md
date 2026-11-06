<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: MIT
-->

# DPF DOCA validation

The DOCA profile now lives in `examples/dpf`, replacing the kernel OVS profile.
The results below were collected before this source-directory consolidation.
Paths naming `examples/dpf-doca/output/` and the `dpf-stock` stack identify
historical benchmark evidence; they do not describe a second shipped stack.

## Source consolidation checks, November 6, 2026

The DOCA implementation replaced the kernel OVS sources in `examples/dpf`;
the duplicate `examples/dpf-doca` sources and kernel OVS CNI adapter were
removed. Existing ignored benchmark artifacts remain at their recorded paths.
The composed source inventory selects the pinned Library mlx5 device and its
`docaflow` module for both host/DPU pairs, with one DPF stack named `dpf-doca`.

Build-cache and daemon preflight tests, source-workspace tests, shell syntax
checks, and the native OVS, platform configuration, registry, reboot and
serial-login provider tests passed locally. The `assert-report-test.py` and
`provision-test.py` lifecycle suites fail on this macOS host because its Bash
lacks `wait -n`; the same failures reproduce from the pre-consolidation sources.
No live VMs were started or requalified for this directory consolidation.

## MTU 9000 comparison after the Spark5 reboot

On 2026-11-05, both existing stacks were restarted on Spark5 with KVM and
reached DPF/Kubernetes Ready before measurement. Each stack retained its six
VMs and existing CPU/RAM allocations. The optimized DOCA device package remains
`sha256:fc5e6a7e14db095e82bf5db1656247e588a8a0cea42a787670ce971018afc7d8`;
stock uses
`sha256:779a838dac79f1b51a021da4d0fa44dab628df6d41d0c834206154bfad3f68c4`.
These are the cached packages from the preceding qualification. The shared
`docaflow` Go sources and `hws_edit.go` are unchanged between the pre-rebase
Library commit `9effdb5` and published commit `b678c92`. This throughput run
uses the cached integration build; the native tests below cover the rebased pins.

Both host endpoints used MTU 9000. The routed workload and endpoint addresses
are the same as below, with temporary rule cookie `0xd0caf10500000004`. One
TCP stream ran for 20 measured seconds after a three-second omission period,
with three alternating forward/reverse repetitions per mode. Both stacks
remained running, and only one carried benchmark traffic at a time. No
compilation or active CPU profiling overlapped the measurements. The interrupted
pre-reboot MTU sweep is excluded.

Receiver Gbit/s, median of three runs; observed ranges in parentheses:

| Execution path | Forward | Reverse |
| --- | ---: | ---: |
| DOCA + shared `docaflow` executor | 3.127 (2.932–3.131) | 3.126 (3.075–3.153) |
| Same device/OVS, offload disabled | 1.905 (1.880–1.942) | 1.912 (1.890–1.917) |
| `dpf-stock`, kernel OVS | 2.185 (2.136–2.202) | 2.209 (2.183–2.235) |

DOCA is **43.1% faster forward / 41.5% faster reverse** than stock OVS,
and **64.2% / 63.5% faster** than the same device with offload disabled.
These are repeated emulator measurements. TCP retransmissions remain present;
the individual counts and raw iperf output are retained with each run.

Every mode passed the following checks:

- Both endpoints reported MTU 9000, and every TCP run reported MSS 8948.
- Three 8972-byte ICMP payloads per direction passed with fragmentation
  disabled, arriving at TTL 62.
- Captured UDP probes contained 9000-byte IPv4 packets, with the expected
  replacement MACs, TTL 64 reduced to 62, intact 8972-byte payloads, and valid
  IPv4/UDP checksums. Small-packet checks passed as well.
- Two flow snapshots on each DPU showed advancing counters for the exact TCP
  endpoint pair and the required MAC/TTL actions. DOCA runs showed
  `offloaded:yes, dp:doca`; both software controls showed `dp:ovs`.
- Each DOCA run advanced the shared executor by 965,646–1,058,249 transactions
  per DPU. Every same-device software run recorded exactly zero new shared
  executor transactions. The stock package has no executor counter.

The same-device software control retained `doca-init=true` and changed
`hw-offload=false`, followed by an OVS restart and rediscovery of port numbers.
Stock retained `doca-init=false`, `hw-offload=false` and the `system` datapath.
After restoring DOCA, an additional confirmation pair measured **3.193 / 3.006
Gbit/s** with passing offload, shared-executor and jumbo-packet checks. That pair
is separate from the three-run medians.

After all bandwidth measurements finished, the full native ARM64 `mlx5` suite
and nested `docaflow` suite passed with CGO enabled against rebased Library
`b678c92` and Core `9da4d569`. OVS mode cycling temporarily left its CNI marker
pods unready; one recovered automatically and the other was recreated before
the final health check. At **16:14 PST on November 5**, both stacks had six
running VMs, two Ready DPUs, two Ready DPU nodes, two Ready SFC agents, no
unready cluster pods, and passing passthrough pings. Temporary rules, routed
addresses/neighbors/routes and iperf servers were removed. Both endpoint MTUs
were restored to 1500; DOCA offload is enabled on `dpf-doca`, while `dpf-stock`
retains software OVS. Vis is responding and both stacks remain running.

Evidence is retained on Spark5 under
`/home/dt-admin/dpf-doca-artifacts/profile/mtu9000-20261105-postreboot/`
and locally under `examples/dpf-doca/output/perf-mtu9000-20261105/evidence/`.
The `doca-on`, `doca-off`, `stock-off` and `restored-on` directories contain
qualified results, raw iperf output, flow snapshots, packet proofs, device
counters and process CPU accounting. `summary.json` contains the aggregates;
`health-final.log` and `fixed-final-health/` record cleanup and readiness.
`compare_mtu9000.py`, `confirm_mtu9000.py`, their existing routing helpers and
`summarize.py` are retained in the local artifact directory; the two runners
also remain in Spark5's parent `profile/` directory.

## Routed qualification after fixes

The branch now executes real routed traffic through the shared `docaflow`
executor. The original passthrough test did not exercise that code. This
qualification replaces that test with MAC replacement and TTL decrement on
**both** DPUs, and compares the same workload against software OVS.

OVS is the control-plane application: its vendor DOCA provider programs the
modeled mlx5 steering resources. The native mlx5 device calls `docaflow` to
execute those programmed packet actions. The library runs inside the native
device, not as a separate guest process. This does not require the example C
application with hardcoded DOCA rules. These are emulated DOCA results on Spark5,
not physical NIC throughput measurements.

### Fixes deployed

The live device package is
`sha256:fc5e6a7e14db095e82bf5db1656247e588a8a0cea42a787670ce971018afc7d8`.
It includes the library working-tree changes on top of
`5406eec66e671322d704f7109e2ee1e1cfc42861`; the gitlink alone does not contain them.
Core, VM images, CPU/RAM allocation and MTU were unchanged.

- Accept OVS's captured inline TTL SET command, take its actual operand from
  STE DW7 (including zero), and execute it through the shared packet editor.
- Prevent an ordinary TTL SET from selecting the legacy NAT64 copy-back path.
- Compile immutable rewrite operations and parsed-field offsets when installing
  patterns; read the current ARG values without copying them per packet. ARG
  writes and execution are serialized by the model event loop.
- Stage edited headers in a bounded transaction. Commit into an exclusively
  owned packet after success, or clone once for borrowed input. Preserve
  failure atomicity and cache invariant IP/transport layout validation.
- Add `rewrite_transactions` immediately after successful shared-executor
  execution. It counts transactions, not distinct packets; one packet may run
  multiple patterns.

### Controlled workload and evidence

Host 1 uses `198.18.1.2/24`, host 2 uses `198.18.2.2/24`, with static next-hop
neighbors. Each DPU has two temporary priority-65000 OpenFlow rules under cookie
`0xd0caf10500000002`. They select the endpoint IP pair and ingress port, replace
both MAC addresses, decrement TTL, and output to the uplink or host representor.
Port numbers are discovered after each OVS restart; they can change.
DPF's SFC agents are paused during the manual-rule test and restored afterward.

Each measurement uses MTU 1500 and one TCP stream:

```sh
iperf3 -c 198.18.2.2 -B 198.18.1.2 -O 3 -t 20 -P 1 -J --get-server-output
```

`-R` selects reverse traffic. Three repetitions per direction alternate
forward and reverse. Only one stack runs traffic at a time; the other remains
up and idle. No CPU/allocation sampling or compilation overlaps these runs.
Optional device statistics stay enabled for the same-stack on/off comparison.

Every qualified run requires two successive flow snapshots on **both** DPUs.
The exact endpoint TCP flows must have MAC/TTL edits and advancing counters.
DOCA mode additionally requires `offloaded:yes, dp:doca` and a positive
`rewrite_transactions` delta on each DPU. Software mode requires `dp:ovs`, no
DOCA offload and, on the instrumented device, exactly zero shared-executor
transactions. All six DOCA runs passed, with approximately 2.84–2.94 million
successful transactions per DPU per run. All six same-stack software runs
recorded zero.

Independent packet captures in every mode verify three UDP probes in each
direction. Packets start at TTL 64 and arrive at TTL 62 with the expected source
and destination MACs, unchanged payload, and valid IPv4 and UDP checksums
(one's-complement residual `65535`). This establishes that both paths perform
the requested routing edits, alongside the TCP bandwidth measurements.

Receiver Mbit/s, median of three runs; observed ranges in parentheses.
These are repeated emulator measurements, not confidence intervals.

| Execution path | Forward | Reverse |
| --- | ---: | ---: |
| DOCA + shared `docaflow` executor | 1,432.7 (1,416.4–1,464.2) | 1,422.0 (1,408.1–1,465.5) |
| Same device/OVS, offload disabled | 401.7 (399.2–407.4) | 394.7 (389.8–401.9) |
| `dpf-stock`, DOCA disabled, kernel OVS | 408.0 (402.9–410.4) | 409.4 (407.0–412.6) |

DOCA is **3.51× forward / 3.47× reverse** versus
the original stock software stack, and **3.57× / 3.60×** versus the same
DOCA stack with offload disabled. Re-enabling offload and restarting OVS
produced a separate confirmation pair at **1,395.6 / 1,368.0 Mbit/s**, again with
positive shared-executor counters and passing flow/header checks. That pair is
not included in the three-run medians.

The two software controls have distinct purposes. The same `dpf-doca` stack
uses `hw-offload=false` **and an OVS restart**, retaining `doca-init=true` because
this vendor DPDK port implementation requires initialization even for software
forwarding. The independent `dpf-stock` stack uses kernel OVS, `doca-init=false`
and `hw-offload=false`. Its older device package has no new executor counter;
its software path is established by configuration and advancing `dp:ovs` TCP
flows, with the same packet checks.

Changing `hw-offload` without restarting initially left DOCA active. The strict
flow check rejected that attempt; it is excluded. Disabling `doca-init` on the
DPDK bridge made its ports unavailable, so that attempt is also excluded.
A subsequent restart changed uplink ofports; rediscovering them corrected the
fixture. An earlier slow flow probe caused by unresolved guest hostnames is
excluded. Guest `/etc/hosts` entries now resolve each DPU's own hostname.
These failures remain in the evidence directory rather than being counted as
successful controls.

### Component costs and regression coverage

Native ARM64, Go 1.26.10, three 300-ms samples; medians for complete
1,500-byte frames. Owned measurements include resetting the edited header
before each iteration so every iteration performs real edits.

| Edit | Previous adapter ns/op | Fixed borrowed adapter ns/op | Fixed owned adapter ns/op |
| --- | ---: | ---: | ---: |
| TTL | 578.2 | 499.4 | 57.2 |
| Route | 966.9 | 576.3 | 144.2 |
| NAT | 791.8 | 562.1 | 130.9 |

The owned route path now takes **144.2 ns with zero allocations**, compared
with the previous adapter's 966.9 ns and two allocations. The borrowed route
path takes 576.3 ns and one 1,536-byte allocation, preserving input isolation.
Standalone `Apply`, which must return an independent packet, remains one
allocation and measured 533.3 ns versus 511.3 ns previously; this is not a
standalone API speedup claim. For 9,000-byte route frames the owned adapter
measured 152.4 ns, while the borrowed adapter measured 1,662 ns.

The full native mlx5 suite, including native shared-library/DMA/ABI probes,
and the nested `docaflow` suite passed with CGO enabled. The copied test modules
resolve Core to the same pinned composed source tree. Pure Go model, editor
and statistics suites also passed independently. A 20-second editor fuzz run
passed **5,722,370 executions**. The zero-allocation regression passes.
Initial attempts with CGO disabled or missing copied-module dependency paths
were harness setup failures; the final full-suite log records the corrected
passing invocation.

The capture regression first failed with firmware status 3 on the original
implementation. After accepting the command, it still failed to forward until
the legacy TTL classifier was fixed. It now checks the captured command,
per-rule values 63 and zero, forwarding, parsed TTL, checksum preservation,
source immutability, and successful-executor accounting. Additional tests cover
invalid descriptors and ownership, zero-allocation owned execution, atomic
failure after a preceding MAC edit, current ARG values, VLAN and large payloads.

### Remaining limits and lab state

These changes remove the demonstrated routing fallback and reduce rewrite
execution cost. They do not eliminate the separate transport ceiling: TLS
framing, per-packet wakeups, native receive/DMA work and bounded-output queue
loss remain optimization opportunities. The earlier profiles below document
those costs. The routed DOCA runs still report TCP retransmissions. No transport
batching or DMA batching change is included, and the component microbenchmark
must not be interpreted as an equal end-to-end speedup.

At 22:53 UTC on 2026-11-05, both stacks had six running VMs, two Ready DPU
nodes, two Ready DPF DPU resources, two Ready SFC agents and no unready cluster
pods. Both passthrough pings passed. Temporary test rules, SFC node selectors,
routed addresses/neighbors/routes and owned iperf servers were removed.
DOCA offload is restored on `dpf-doca`; `dpf-stock` retains software OVS. CNI
markers recovered readiness after OVS restarted. MTUs are 1500. Device
statistics remain enabled on `dpf-doca` for inspection; no CPU, allocation,
mutex or block sampling is active. Vis lists both stacks as running.

Evidence is retained under `/home/dt-admin/dpf-doca-artifacts/profile/` and
mirrored locally in `output/perf-20261105/`. Qualified series are
`routing-fix/repeated-on`, `routing-fix/software-valid-off`, and
`routing-stock/repeated-off`; each has a `results.json` and adjacent per-run
folders with `iperf.json`, flow snapshots and applicable device counters.
`packet-proof-*.json` records received headers. `routing-fix/restored-on`
records the final mode-cycle check. The `run.py`, `route_setup.py`,
`route_run.py`, `route_capture.py` and `restart_ovs.py` helpers retain the exact
lab procedure. `rewrite-bench-fixed.txt`, `fix-full-tests-native.txt` and
`fixed-final-health/` contain the final component and health checks.

## Initial qualification before routing fixes

This is a separate qualification from the kernel OVS DPF example.

Local configuration tests pass. Native OVS initializer tests cover both 2 MiB
and 512 MiB hugepages, native DPDK ports, missing vendor DOCA support, allocation
failure, refusal to silently restart a running software datapath, and terminal
port probe failures. The copied build-cache workflow tests pass.

On 2026-11-05 Spark5's installed client and daemon were upgraded to the pinned
core and verified to match (SHA256
`b397e1ac1f1abab9e89aa6fb5726761809a2f10522fc0e1275106c5183d34d09`).
`vm doctor` passed. Both native devices, all three VM images and the DPF
container images built successfully. The replacement RShim daemon passed its
startup check inside the vendor HostAgent image.

The DOCA run brought all six VMs up. DPF bootstrap, configuration and
provisioning completed.
Both DPUs reached DPF Ready and Kubernetes Ready; the external reboot workflow
and authenticated RShim checks passed on both installed operating systems.
Both BFB transfers used FIFO fallback and completed with error zero. RShim DMA
was not activated.

The first DOCA initialization exposed an mlx5 counter-capacity issue: the kernel
held 128 counters, leaving too little room for DOCA's minimum 32,768-counter pool
within the previous 32,768-counter total. The local library fix increases the
total to 65,536 and advertises both capacity fields correctly. The new coexistence
regression fails without the fix and passes with it; the full mlx5 model test
suite passes. The live mlx5 package includes this working-tree fix and has digest
`sha256:779a838dac79f1b51a021da4d0fa44dab628df6d41d0c834206154bfad3f68c4`.
The library gitlink alone does not yet include the fix.

Both DPUs run vendor OVS with `doca-init=true`, `dpdk-init=true` and
`hw-offload=true`. Native DPDK ports `p0`, `p1` and `pf0hpf` have positive
ofports and empty error fields. Both DPF service interfaces and the
`iperf-passthrough` service chain reached Ready on both DPUs. A transient public
registry pull failure on DPU 1 was resolved by importing the exact kube-proxy
image already cached on the DPU control plane.

The host PFs use MTU 1500 and `192.0.2.1/24` / `192.0.2.2/24`. Four pings
passed with no loss. A single TCP stream from host 1 to host 2 transferred
2,444,623,872 bytes in 20.005 seconds: **977.6 Mbit/s receiver throughput**,
with 125 sender retransmissions. Both DPUs showed matching TCP flows with
`offloaded:yes, dp:doca` and advancing packet and byte counters. This is an
emulator connectivity/offload qualification, not a hardware throughput result
or a production performance qualification.

The reverse TCP run measured **1,356.9 Mbit/s receiver throughput** over
30 seconds, with 721 sender retransmissions. Successive flow dumps again
confirmed advancing DOCA counters on both DPUs. The temporary iperf server
was stopped after testing; the stack, service chain and host PF addresses remain
in place for further tests.

Spark5 uses `/home/dt-admin/dpf-doca-state`, selected by the host-local
`/home/dt-admin/dpf-doca/.vm.cfg`. Enter that checkout before invoking `vm`, or
pass `--state-dir /home/dt-admin/dpf-doca-state`. The original three
`mlx5-doca-*` demo VMs are stopped to avoid competing with performance tests.
Build and deployment evidence is under `/home/dt-admin/dpf-doca-artifacts/`.
Results are `iperf-doca-forward.json` and `iperf-doca-reverse.json`; the reverse
run's flow snapshots are `iperf-doca-reverse-flows-192.168.50.{21,22}.log`.

Vis was restarted with `VM_STATE_DIR=/home/dt-admin/dpf-doca-state` and the
matching installed `/usr/local/bin/vm`. At the end of the DOCA run its snapshot
reported the stack running,
all six VMs running, all four devices ready and no warnings. Open
[dpf-doca in Vis](http://spark5-shared:8787/?editor=&stack=99a509e5a4028600).
The old Vis URL selected a stack from the default state directory.

The subsequent [kernel OVS comparison](#historical-kernel-ovs-comparison) measured 400.6 Mbit/s
forward and 392.4 Mbit/s reverse with matching images, devices, CPU/RAM, endpoint
MTU and test durations. The DOCA measurements above were 2.44× and 3.46× those
rates. Each is a single run in the emulator. `dpf-doca` was stopped for that
baseline test, then restarted for the investigation below. Both stacks remain
running; `dpf-stock` was idle during the new measurements.

## Performance investigation, 2026-11-05

The passthrough plateau is primarily a packet transport/receive-path limit.
There is also a separate compatibility gap: OVS's inline TTL SET command is
rejected before it reaches the new `docaflow` executor. A successful passthrough
iperf run therefore does not qualify the new header-rewrite code.

The same installed client, daemon, images and mlx5 package described above were
used. No forwarding implementation was changed during this investigation.
Device `profiling: "true"` was enabled temporarily for Go CPU/allocation profiles
and queue counters. Host `pidstat`, `vmstat` and a separate Linux `perf` capture
covered costs outside Go. CPU and allocation captures ran in separate iperf
tests; the Linux CPU capture did not overlap Go CPU sampling. Both host PFs were
returned to MTU 1500 afterward.

### Measurements

Receiver throughput; one TCP stream unless noted. These are individual runs,
not confidence intervals. Profiling, Kubernetes background activity and host
scheduling introduce variation, so small differences are not speedup claims.

| Experiment | Duration | Receiver Mbit/s | Retransmits |
| --- | ---: | ---: | ---: |
| Passthrough, profiling off, forward | 20 s | 1,534.2 | 1,442 |
| Passthrough, profiling off, reverse | 20 s | 1,441.5 | 1,940 |
| Passthrough, profiling off, four forward streams | 20 s | 1,609.6 | 5,087 |
| Passthrough, Go CPU capture | 30 s | 1,480.8 | 1,591 |
| Passthrough, allocation capture | 20 s | 1,430.5 | 1,108 |
| Passthrough, MTU 9000, statistics enabled | 20 s | 3,056.4 | 44 |
| TTL decrement, CPU capture, **software fallback** | 30 s | 531.2 | 169 |
| Fixed TTL 63, CPU capture, **software fallback** | 30 s | 536.4 | 331 |
| Final passthrough, profiling off, forward | 20 s | 1,484.8 | 877 |
| Final passthrough, profiling off, reverse | 20 s | 1,479.7 | 1,672 |

Passthrough flow dumps show the endpoint MAC pair and `offloaded:yes, dp:doca`
on both DPUs. OVS masks protocol/IP fields in this L2 chain; a displayed ICMP
prototype with a zero protocol mask can also carry the TCP workload. Validate
the mask, endpoint MACs and advancing counters, rather than requiring a textual
`tcp` token. The rewrite tests instead show the exact TCP flow as `dp:ovs`,
`actions:set(ipv4(ttl=63)),p0`, and `dp-offload-info:'Invalid input'`.

### Confirmed loss and expensive paths

In the 30-second passthrough CPU run, host 1 accepted about 3.838 million TX
frames. DPU 2 recorded 1,584 `queue_full_drops` and host 2 recorded seven
`rx_no_buffer_drops`. Their sum matches the 1,591 TCP retransmits. An independent
20-second run recorded 64 queue-full drops on DPU 1 and 1,044 on DPU 2, matching
its 1,108 retransmits. These are aggregate counters, not packet-sequence traces,
but the repeated agreement identifies output backpressure as the main observed
loss mechanism. Full completion queues were not the main loss source.

The source maps `queue_full_drops` to `SendFull` in `model/packet.go` and to the
failed output admission in `model/switch_packet.go:deliverSwitchPacket`. For
DPU 2's forward flow the destination is the host PF transport. Core's peer link
has a bounded 256-message TX queue. Its writer sends one framed TLS message per
packet, and its reader publishes a notification for each received message.
The fabric endpoint also performs a write per frame and requests a wake when
TX capacity becomes available. Existing coalescing and packet pools already
avoid some redundant work; neither path is currently a batched packet API.

The initial traffic run produced roughly 550,000–620,000 context switches per
second while the machine retained about 25–29% idle CPU. Four streams improved
aggregate throughput only 4.9%; they did not scale it fourfold. Jumbo frames
roughly doubled throughput and sharply reduced loss. Together these indicate
substantial per-packet handoff costs and localized backpressure, rather than
exhaustion of all host CPU capacity. The idle stock stack still consumes
background resources; these results are not an isolated-host ceiling.

In host 2's 26-second Go CPU window, `Link.read` accumulated 12.81 CPU-seconds,
`receiveMetadata` 10.62, DMA transfer 6.58, and runtime scheduling 9.93. These
inclusive paths overlap and must not be added. DPU 1 spent 11.04 CPU-seconds in
peer reads and 7.70 in fabric writes. Linux `perf` independently showed syscall,
scheduling, TLS, DMA and packet-match work. Go's unresolved external/C samples
also include QEMU/KVM activity; they must not be labeled as editor CPU time.

The passthrough profile contains no sampled `docaflow` rewrite execution, in
agreement with the output-only flows and source dispatch. DPU 1's allocation
capture attributed 89% of approximately 37 MiB over 16 seconds to TLS/peer reads.
This is low compared with the packet byte rate: the existing packet pooling is
working. Whole-frame editor allocations are an additional cost for rewrite
workloads, not the explanation for this passthrough result.

### Inline rewrite integration gap

DPF continuously reconciles its OpenFlow rules and removed an initial temporary
TTL rule. Those preliminary `ttl-cpu`/`ttl-alloc` runs are excluded as rewrite
measurements. For the controlled tests, the service-chain DaemonSet was
temporarily restricted to worker 2, leaving worker 1's established forwarding
rules in place. A private-cookie rule on worker 1 then changed TTL for the test
traffic. The rule and temporary node selector were removed afterward, and the
DaemonSet returned to two ready pods.

Both decrement and fixed-TTL variants fell back to software. Vendor logs report
matcher creation `ENOTSUP`, followed by `rte_flow` invalid input. A firmware
capture ties that high-level error to a concrete device rejection:

| Captured field | Value |
| --- | --- |
| Command | `0x0a01`, MODIFY_GENERAL_OBJECT |
| Object | `0x40`, STC; owner 2, allocation base `0x400` |
| Action position/type | DW6 / `0x06` inline SET |
| Inline descriptor | `10 0a 00 08 00 00 00 ff` — eight-bit TTL SET template |
| Firmware response | `0x03`, bad parameter |

For example, capture record 1,026 failed at 22:02:23.196 UTC; the corresponding
OVS matcher error followed at 22:02:23.275 UTC. Records 1,736 and 8,537 repeat the
same rejection. The 60-second capture reached its bounded record limit, so it
is not a complete command history; the failed descriptors were retained.

`model/hws_stc.go:modifySTC`, case `5, 6`, accepts inline metadata or EtherType
edits only. The captured TTL descriptor satisfies neither branch. The GTA
decoder also handles inline SET through the metadata/EtherType path. By
contrast, `0x0e` ACC_MODIFY_LIST installs a pattern that can reach
`model/hws_rewrite.go` and the new library. Merely accepting the inline command
would be insufficient: its per-rule value from STE DW7, packet execution,
checksums and parsed-match updates must all reach the shared executor. This is
a confirmed missing integration path, not evidence that the editor is slow.

### Rewrite microbenchmarks and optimization priorities

Added `BenchmarkDOCARewrite` in the owning library's
`devices/mlx5/model/doca_rewrite_benchmark_test.go`. It compares clone-only,
standalone library, and mlx5 adapter execution for identical TTL, captured DOCA
MAC+TTL route, and address+TCP-port NAT edits. It verifies that both executors
produce the same changed packet and preserve borrowed input before timing.
The existing route/checksum/atomicity tests provide independent correctness
coverage. Fixtures and initial parsing are outside the timed loop.

Native Spark5 ARM64, Go 1.26.10, three 300-ms samples, medians below. Sizes are
complete Ethernet-frame bytes, not IP MTUs. No iperf test ran concurrently with
the final benchmark set.

| 1,500-byte frame | Library ns/op | Adapter ns/op | Library / adapter bytes allocated |
| --- | ---: | ---: | ---: |
| TTL | 465.8 | 578.2 | 1,536 / 1,544 |
| MAC+TTL route | 511.3 | 966.9 | 1,536 / 1,584 |
| Address+TCP-port NAT | 495.5 | 791.8 | 1,536 / 1,568 |

Clone-only took 459.2 ns. The library allocates once per invocation; the adapter
allocates twice because it also copies operands. For 9,000-byte route frames,
the library/adapter medians were 1.548/2.074 microseconds. These are component
costs, not predictions of end-to-end throughput.

Recommended order of work:

1. **Connect inline SET to `docaflow`.** Turn the retained STC capture into a
   regression covering command acceptance, GTA values, atomic execution,
   checksum residuals and parsed-match state. Then require the exact iperf TCP
   flow to show `offloaded:yes, dp:doca`. This removes the demonstrated rewrite
   fallback before attempting to optimize its execution time.
2. **Batch transport work and reduce wakeups.** Drain bounded packet batches per
   TLS write, retain frame boundaries on receive, and notify on useful queue
   transitions. Preserve authentication, control-plane fairness, bounded
   buffering and prompt counted drops. Larger queues alone can hide bursts;
   they do not remove the measured service cost. Do not reinstate indefinite
   retry of a blocked switch output—the existing source documents why that
   harmed concurrent TCP flows.
3. **Compile rewrite dispatch once.** `patternHasRewriteActions` scans the
   immutable pattern and several legacy classifiers for every packet. Resolve
   that dispatch and typed match-field offsets when installing the pattern.
   In the route-adapter microprofile, classification used 13.1% of sampled CPU
   and string-based `set` calls 9.7% inclusive. Preserve the existing legacy
   pattern routing rules.
4. **Remove avoidable rewrite copies with explicit ownership.** `docaflow.New`
   unconditionally clones the frame, even when the adapter already owns it.
   Clone/allocate consumed 20.9% inclusive CPU in the adapter microprofile,
   with additional GC work elsewhere. An owned-frame transaction can validate
   first and commit header changes only after success, retaining the public
   borrowed-input contract. Eliminate the per-packet ARG copy only under the
   model's proven serialization or immutable/versioned operand ownership.
5. **Reduce receive DMA and parsing overhead.** Batch compatible DMA operations
   without weakening protection/preflight checks, and use resolved field
   offsets in hot packet-match paths. Cache invariant packet layout within an
   editor for multi-field NAT: each current edit repeats IPv4/TCP validation.
   Parsing was only 3.2% of the route microprofile, so it ranks behind copies
   and classification; checksum-delta arithmetic is not the first target.

The full model suite passed both locally and natively on Spark5; the standalone
`docaflow` suite and focused route/checksum/atomicity tests also passed. Only
benchmarks and investigation documentation were added for this phase; the
optimization proposals and inline-command fix are not implemented.

Evidence is under `/home/dt-admin/dpf-doca-artifacts/profile/` on Spark5, with a
local copy in `output/perf-20261105/`. Important files include each run's
`iperf.json`, flow dumps and counter snapshots, `perf-forward/perf.data`,
`rewrite-bench-steady.txt`, `adapter-bench.pprof`, and
`ttl-set/rejected-stc-summary.json` plus the corresponding command binaries.
Initial startup failures and preliminary rules removed by DPF are retained as
diagnostic artifacts, not counted as successful rewrite tests.

### Final lab state

Profiling was disabled and both endpoint MTUs restored to 1500. The first
restart for that configuration left both DPUs stalled during initrd boot;
restarting each DPU separately recovered them. The cause of that boot stall
was not established. After Kubernetes networking became reachable, the SFC
agents were restarted to recover from their API-service startup timeout.
Both DPU nodes and all DOCA cluster pods subsequently became Ready. The final
forward/reverse tests above passed, with advancing endpoint-flow counters and
`offloaded:yes, dp:doca` on both DPUs. Temporary TTL rules and the SFC node
selector were removed, and the test-owned iperf server was stopped. The final
checks are retained in `final-health/` alongside both `final-*-ready/` runs.
At 22:17 UTC, both `dpf-doca` and `dpf-stock` had two Ready DPU nodes, two
Ready DPU resources and no unready cluster pods. Vis listed both stacks as
running. Both stacks were left up for continued work.

## Historical kernel OVS comparison

Collected on November 5, 2026; this baseline profile is no longer shipped.


Before the DOCA replacement, `examples/dpf/vm.yaml` and its kernel OVS flavor were deployed as
`dpf-stock`. Bootstrap, configuration and provisioning passed, including both
verified external reboots and authenticated RShim checks of the installed OS.
Both DPUs reached DPF Ready and Kubernetes Ready. The earlier `dpf-doca` stack
was stopped before this test. Both stacks were subsequently left running after
the [routed DOCA comparison](#routed-qualification-after-fixes).

Both examples used identical VM image hashes, CPU/RAM allocations, native
device package digests, stock BFB and DPF release. Core was
`a360c051346e150c54ee8e8b02bb9a71bf527a16`; library was
`5406eec66e671322d704f7109e2ee1e1cfc42861` plus the counter-capacity fix described
in [DOCA validation](#initial-qualification-before-routing-fixes). The prepared VM images and
HostAgent container archive were reused from that run. Cached kube-proxy and
DPF system images were imported into the DPUs to avoid transient public-registry
connection resets.

Both DPUs reported `br-sfc` datapath `system`, `doca-init=false` and
`hw-offload=false`. Ports `p0`, `p1` and `pf0hpf` were type `system`, with
positive ofports and empty errors. For the test, `pf0hpf` was added to `br-sfc`
as a kernel port before applying [the shared passthrough chain](iperf.yaml).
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
