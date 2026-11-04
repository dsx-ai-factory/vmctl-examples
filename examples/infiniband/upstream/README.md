<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Upstream InfiniBand compatibility profiles

This workflow runs unchanged tests from linux-rdma/perftest, rdma-core Pyverbs,
and Google's rdma-unit-test against the emulated mlx5 InfiniBand HCAs. It runs
explicit selected profiles, records every selected test and discovered test
name, and returns a failure when a selected test fails, times out, produces
incomplete evidence, or unexpectedly skips. No profile is a complete
upstream suite or InfiniBand conformance certification.

The runner requires native Linux x86_64 or ARM64 with KVM, the installed matching `vm`
client and daemon, and the composed source workspace. It owns two disposable
guests named `infiniband-a` and `infiniband-b` and the `infiniband` stack. It
refuses to take over an existing fixture with those names.

## Prepare and build

From the examples checkout, enter the composed workspace using the documented
[source workflow](../../../docs/source-dependencies.md). When developing with
separate library/core checkouts, select them through `VMCTL_LIBRARY_SOURCE`
and `VMCTL_CORE_SOURCE` before entering the workspace.

```sh
./source-workspace bash
bash examples/infiniband/build.sh
python3 examples/infiniband/upstream/prepare.py
bash examples/infiniband/upstream/build.sh
```

On native ARM64, build the ARM guest parent and use the pinned ARM toolchain:

```sh
bash examples/infiniband/build.sh
python3 examples/infiniband/upstream/arm64/prepare.py
bash examples/infiniband/upstream/arm64/build.sh
```

The shared runner selects the native guest manifest, image, and verified
toolchain inputs. It checks both running guests use the same architecture
as the host, host CPU passthrough, and KVM. The [ARM build](arm64/README.md)
uses the same pristine test revisions and package pins with the official
Bazel ARM64 binary.

Build the Ubuntu parent image required by `examples/infiniband/build.sh` first
if it is not already installed. The upstream image extends the resolved
native `infiniband/guest-amd64:latest` or `infiniband/guest-arm64:latest` image.
Its parent layer identities are retained
inside the image and its resolved image layers are recorded for every test run.

Preparation is a separate download step. [sources.json](sources.json) pins the
rdma-core v61.0 archive, Google revision
`bfb14becd4bc2ab1cd6d9081f891ebdae7799366`, and Bazel 7.2.1 by SHA256. The image
requires Ubuntu `python3-pyverbs=61.0-2ubuntu3` and
`perftest=25.01.0+0.80-1build1`. Perftest's corresponding upstream reference is
`6730e979998f8e58dfccf3de0b7d8bea6536fe4c`; the executed binaries come from the
pinned Ubuntu package. Their own `-V` output reports version 6.24.

`prepare.py` downloads or copies inputs into `build/inputs/`, verifies every
archive/tool hash, stages the build helper, and derives a test-source hash
manifest directly from archive bytes. The image build receives this complete
context. Downloads cannot silently replace corrupt cached inputs. Reuse a
previous preparation without network access:

```sh
python3 examples/infiniband/upstream/prepare.py --cache /path/to/verified/inputs --offline
```

Normal image caching remains enabled. Apt and Bazel fetch their build
dependencies inside the image; Google dependency versions come from its
unchanged `MODULE.bazel`, and the resulting Bazel lockfile and binary hashes
are retained. Missing pinned packages or a Google compilation failure fail
the image build. Source pins make the test inputs reproducible; the workflow
does not claim bit-for-bit reproducibility of the OS or compiler outputs.

## Select and run

```sh
python3 examples/infiniband/upstream/run.py --plan --profile baseline
python3 examples/infiniband/upstream/run.py --profile baseline
python3 examples/infiniband/upstream/run.py --profile expanded --suites pyverbs google
python3 examples/infiniband/upstream/run.py --profile queue-stress
```

Use `--output /absolute/fresh/directory` to choose an evidence directory. The
default is a fresh timestamped directory under `examples/infiniband/output/`.
Use `--image NAME` to select an already prepared compatible image. For example,
the initial qualification image `infiniband/upstream-amd64:20261103` remains
usable when it passes the same source and package checks. Run preparation
before testing even when reusing an existing image.

| Profile | Perftest | Pyverbs | Google |
| --- | ---: | ---: | ---: |
| [baseline](profiles/baseline.json) | 28 pairs | 66 named tests | 40 named tests |
| [expanded](profiles/expanded.json) | 52 pairs | 78 named tests | 63 named tests |
| [queue-stress](profiles/queue-stress.json) | 14 pairs | Not selected | Not selected |

Perftest runs RC SEND, RDMA READ, and RDMA WRITE bandwidth/latency tests with
64- and 4097-byte messages, plus UD SEND latency with 64- and 1024-byte
messages. Each combination runs with both server/client placements. Each
client must report exactly one row for the requested size and 1,000
iterations, and both processes must exit zero. The data path uses IB LIDs;
TCP on the management network exchanges setup information. Ordinary perftest
25.01 does not validate payload contents. Its timings measure this emulator,
not physical InfiniBand hardware performance.

The expanded perftest matrix adds 16 UC SEND/WRITE bandwidth/latency pairs
with the same two sizes and placements, and eight RC atomic bandwidth/latency
pairs covering 64-bit compare-and-swap and fetch-and-add. Atomic transfers use
eight-byte messages and one outstanding request.

The separate queue-stress profile runs bandwidth tests with a requested
1,024-entry send queue and 4,096 iterations to reuse cyclic queue storage.
It covers RC SEND/WRITE/READ/CAS/FAA and UC SEND/WRITE in both endpoint
placements, using 64-byte data or eight-byte atomics. SEND requests a
1,024-entry receive queue; READ and atomics request 16 outstanding credits.
CQ moderation stays one, and each pair retains the 60-second guest bound.
The runner requires the reported TX/RX depths and credits to match the
requests, so upstream clamping cannot masquerade as the selected workload.
Both endpoints must exit zero and the client must report all 4,096
iterations. These checks establish operation/completion behavior, not payload
integrity, actual simultaneous wire operations, or hardware performance.

Pyverbs and Google run their upstream resource/API and local-HCA loopback
tests. The expanded profile adds legacy and extended CAS/FAA, a request for
12 outstanding RDMA-read/atomic credits, CQ events,
zero-length operations, and additional RC/UD traffic and access-error cases.
Assertions and test bodies remain pristine. The inventories explicitly mark
discovered cases outside the selected profile as not executed; they are not
passes or skips. The seven built Google binaries are device, PD, CQ, MR, QP,
RC, and UD tests; other upstream binary targets are outside this workflow.

The expanded Google `SendManyWithOneOutstanding` case retains its original
40 rounds of 50,000 SENDs and byte-by-byte payload assertions. It has a
20-minute guest timeout because the initial 90-second limit interrupted
the test inside those assertions. Its CQ waits and workload are unchanged;
failure to finish within the new bound is still a timeout, never a pass.
It runs last so shorter cases finish before this workload.

Google detects its provider from the RDMA device-name prefix. Immediately
before its tests, the runner renames the disposable guest's device to
`mlx5_0`, verifies that the PCI device identity did not change, and records
the action. It does not patch Google's provider detection.

The baseline and expanded profiles declare skips for eleven exact test/reason combinations. Five
raw-packet QP tests require Ethernet, and one negative GID-query test requires
an empty GID slot. Five UD resource tests use upstream's randomized extended
QP helper, which chooses `IBV_QP_CREATE_BLOCK_SELF_MCAST_LB` solely from the
Mellanox vendor ID without checking the `block_lb_mc` capability. Multicast
and its loopback controls are outside this unicast profile, and that
capability remains unadvertised. The five resource tests may therefore
report their exact upstream `EOPNOTSUPP` skip when that random flag is chosen;
their pass/skip counts can vary between runs. Real UD extended-QP and CQ
traffic tests must still execute and pass.

A skip is accepted only for the exact declared test and exact upstream
reason. Accepted skips remain `allowed_skip`, contribute zero
passes, and make the overall result `passed_with_skips`. Every other skip
fails the selected profile. An entirely skipped suite cannot succeed.
The profiles are compatibility targets, not a statement that every current
emulator revision passes them.

## Evidence and cleanup

`report.json` retains the profile, source pins, source snapshot, discovered
inventories, resolved image layers, package and executable identities, exact
argv, recorded exits, timeouts, and every selected outcome. Raw stdout/stderr,
Google XML, compiler logs, native device logs, guest kernels, serial logs,
and OpenSM logs remain beside it. Every run compares pristine upstream
test-source hashes against the verified archives before executing tests.

Each test runs in a bounded transient guest systemd unit with an additional
`timeout`; each unit is explicitly stopped before the next case. Perftest
also confirms its server listener before starting its client. The runner
continues after ordinary case failures. A cleanup failure stops further
workloads. A `finally` block owns cleanup from the start of a partial stack
startup, including SIGINT/SIGTERM, and compares final VM and stack
inventories with the baseline. The EC2 host and cached images remain.

Read the diagnostics as well as the case counts. An operation passing does
not make unrelated kernel or management warnings disappear, and this runner
does not classify those warnings as harmless. These profiles do not exercise
endpoint restart, IPoIB, RDMA CM, all provider extensions, or all upstream
stress cases. Driver and PCI lifecycle recovery is a separately invoked gate.

## Driver and PCI lifecycle recovery

The AMD64 quiesced FLR profile passed on 2026-11-04 with three resets per
endpoint and 42 content-checked transfer pairs. It requires the native runtime
from [core revision 83e0cd9a](https://github.com/NVIDIA/vmctl/commit/83e0cd9a34b7a845013617f870dea7e7e2ef76ec);
updating library sources alone does not add FLR to an older installed runtime.
See the [audited validation record](https://github.com/NVIDIA/vmctl-library/blob/bc02e8cb3e97529548fd3cfcc37c3cb9d9f70b7e/docs/validation/infiniband-pci-flr-20261104.json)
for source identities and limits. ARM64 guest FLR remains unqualified.

```sh
python3 examples/infiniband/upstream/run.py --lifecycle unbind-rebind function-reset --reset-cycles 3
```

This mode owns a fresh pair of guests and runs no upstream suite selections.
It verifies the fixture's payload-checking probe source/binary identities,
then checks bidirectional RDMA READ, RDMA WRITE, and UD payloads before any
disruption. It performs driver unbind/rebind once on each endpoint and function
reset three times per endpoint by default, alternating endpoints between
cycles. `--reset-cycles` accepts 1 through 100. OpenSM is
stopped and confirmed to have no remaining main process before removing an
HCA. Each action must complete a real driver-unbind/driver-bind transition;
the function-reset case additionally writes the selected function's reset
interface while unbound, using an explicitly advertised FLR or AF-FLR method.
The corresponding PCI configuration capability must also be present. The
helper reads back `reset_method` to prove that only that method is selected
before writing the reset interface, then restores and checks the original
method preference. It never substitutes a reset of the PCI bus.

After each action, a new OpenSM execution must produce a fresh `SUBNET UP`,
both ports must become ACTIVE with distinct LIDs, and the original node
GUIDs, port GUIDs, and GIDs must survive. Six fresh bidirectional,
content-checked transfer pairs must then pass. The report keeps capabilities,
before/after driver states, exact actions, recovered identities, and both
endpoints' payload results. Each action also checks the guest boot identity,
unrelated PCI driver bindings, and non-HCA network identities/state. The peer
must remain reachable with its original boot identity, PCI function and driver
binding throughout the sequence. Guest control-channel checks use `vm shell`;
they do not establish uninterrupted Ethernet packet delivery. The fresh
payload probes use Ethernet for coordination and InfiniBand for their data.
A reset file's existence alone cannot pass this
gate. Missing explicit function-reset support produces `unqualified`, not a
pass or accepted skip, and the command returns nonzero. A failed transition
or recovery aborts further lifecycle actions and still removes the owned
guests. This is a **quiesced function-reset** gate: the driver is unbound before
reset. It does not qualify resetting a live driver with outstanding application
work. Model/native reset regressions and existing endpoint-restart fixture
tests remain separate gates.

When testing a core change inside the repository's disposable outer development
VM, `--vm /absolute/path/to/vm` selects its checkout-built client. The runner
still requires native KVM and verifies that the selected executable and state
directory match the running `vm-daemon.service`. This option does not bypass
the core repository's disposable-VM workflow. Ordinary library/example runs
continue to use the installed `vm` from `PATH`.

## NICo discovery compatibility

The optional [NICo discovery helper](nico/build.sh) builds on the upstream
image and calls the unchanged, pinned NICo `discovery_ibs` function through
an explicitly authored caller. It also runs two pristine classifier unit
tests. This checks read-only InfiniBand discovery; it does not run Scout or
the controller and does not establish full NICo qualification.

After `infiniband/upstream-amd64:latest` exists, run from this directory:

```sh
python3 nico/prepare.py
bash nico/build.sh
```

The resulting image is `infiniband/nico-discovery-amd64:latest`. Run the
repeatable check with owned guests and retained provenance/cleanup evidence:

```sh
python3 nico/run.py --image infiniband/nico-discovery-amd64:latest --output /absolute/fresh/directory
```

For a separate check inside an owned guest with the expected HCA, invoke:

```sh
python3 /opt/upstream/nico/check-discovery.py --device <RDMA-name> --expect-pci <fullBDF> --expect-guid <node_guid-without-colons>
```

The helper records its authored-caller provenance alongside pinned upstream
sources, Rust inputs, pristine hashes, binaries, and build logs under
`/opt/upstream/nico`. Building the image alone does not prove runtime
discovery; retain and check the guest result separately.

Run the host-side harness regressions without KVM or network access:

```sh
bash examples/infiniband/tests/harness/test.sh
```
