<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Weave on BF4 and ConnectX-9

This draft example runs the public DOCA Platform WeavePhysical tests against an
**already provisioned, dedicated two-node BF4/CX9 fixture**. It preserves the
DPF installation and uses the original 28-test selection and throughput
assertions. It is a reuse/qualification workflow, not an automated cold installer.

The companion [library PR #43](https://github.com/NVIDIA/vmctl-library/pull/43)
provides BF4/CX9 frontends backed by `devices/mlx5/shared/model`. Both profiles and the
existing mlx5 device use the shared HWS rewrite adapter and docaflow executor.
Device-specific privileges, VF support, SF geometry and peer names remain
separate profile choices. Main's HWS selector port is already merged through
library PR #42.

The device branch still needs compatible Core firmware and 64-bit BAR APIs,
so the ordinary repository dependency pins alone are not sufficient for this
draft. See the library's `docs/weave-devices.md`; its
`scripts/test-weave-devices.sh /path/to/compatible/core` runs both profiles,
race checks and all three staged native builds. The recorded physical result
below predates that consolidation; the refactored devices have local regression
and build validation, but have not rerun the physical Weave suite.

## Prepare the upstream tests

Obtain the public [DOCA Platform source](https://github.com/NVIDIA/doca-platform/tree/e79ad3078c9a9051ec41d3512d57c66ceab585ff)
at revision `e79ad3078c9a9051ec41d3512d57c66ceab585ff`. Supply its extracted source
directory, not a moving branch. The preparer checks the original SHA256 of each
modified file and applies MIT-licensed transformations into a new directory.

```sh
python3 examples/weave/prepare.py /path/to/pinned/doca-platform /path/to/prepared-weave
bash examples/weave/build.sh /path/to/prepared-weave /path/to/weave.test
```

The transformations make four explicit harness adaptations:

- Map the second CX9 rail from PCI domain 1 to domain 0, bus 2.
- Continue the ordered suite after a failed test so low throughput does not
  suppress isolation checks.
- Run both original TCP directions before their unchanged throughput assertions.
- Skip BeforeSuite provisioning only when `WEAVE_REUSE_PROVISIONED=1` and the
  WeavePhysical label is selected.

Production Weave services are unchanged. The original 8 Gb/s TCP and 300 Gb/s
RDMA thresholds remain in place. The optional dry-run reporting transformation included
with the topology preparer is historical tooling; this workflow does not use
dry runs as qualification evidence.

## Run against the owned fixture

Run from a management environment with `kubectl`, Python 3 + PyYAML, Go, access
to both host nodes/BMCs, and the deployment's existing kubeconfig and CI setup-info
file. The expected ownership ConfigMap is
`kube-system/vmctl-weave-physical-fixture`, key `fixture`. Its value must match
`WEAVE_FIXTURE_ID`; use the marker created when the dedicated fixture was
bootstrapped. Do not mark an unrelated cluster merely to bypass this check.
Both DPUs must already be Ready, with Weave services healthy and no leftover
test virtual networks or attachments. Resolve duplicate SF MACs before running.

Set the image/chart and disposable-lab credential variables listed at the top
of `run.sh`. Supply credentials through your existing environment/secret
workflow; this example contains none and does not retrieve hardware-backed
secrets. `NETUTILS_IMAGE` must be an untagged repository because upstream appends
`TAG`. Publishing artifacts, if separately authorized, defaults to
`nvcr.io/0494871591892252/devtech-core`.

```sh
export WEAVE_REUSE_PROVISIONED=1
export WEAVE_FIXTURE_ID=your-existing-fixture-marker
export WEAVE_TEST_BINARY=/path/to/weave.test
bash examples/weave/run.sh /path/to/prepared-weave /path/to/kubeconfig \
  /path/to/ci-setup.yaml /path/to/new-evidence
```

The binary's adjacent JSON build stamp must match both its bytes and the prepared
source manifest. Omit `WEAVE_TEST_BINARY` to compile directly from the verified
prepared source. The evidence directory must not exist. The runner captures
Ginkgo JSON, JUnit, a suite log, raw result and before/after DPF resource identity
snapshots. Suite prerequisites are retained; test networks and remote traffic
containers use upstream per-test cleanup. Do not destroy the fixture between
normal reruns. After an interrupted run, inspect and clean only its test-owned
attachments/networks before retrying.

The runner returns failure when the original suite fails, including throughput.
An explicit, separate functional assessment is available:

```sh
python3 examples/weave/assess.py /path/to/new-evidence/ginkgo.json
```

It accepts only positive measured throughput failures with the expected upstream
assertion shape. Dry runs, missing/skipped tests, traffic errors and isolation
failures do not qualify. The raw result is never rewritten.

## Topology and fresh provisioning

`fleet.template.yaml` records the qualified ten-VM topology: two host/DPU pairs,
four BMCs, a control VM and fabric. Each pair attaches two dual-plane CX9 devices
and one BF4, for 24 native device attachments. The second rail is on domain 0,
bus 2. Device build paths refer to the companion library staging outputs.

The `${...}` fields are required local inputs, **not directly runnable vmctl
interpolation**. The template deliberately omits image credentials, private
filesystem paths, firmware catalog contents and DPA library paths. Existing
images, the matching runtime and the DPF control plane must be supplied by the
fixture owner. Do not run `vm stack up` against this template as a cold installer.

Fresh provisioning remains a follow-up: package the control/host/BMC images,
operator setup, physical underlay, NCO discovery and DPU console/power adapters
as a supported bootstrap entrypoint. The existing `examples/dpf` workflow is
useful context but is not a drop-in BF4 Weave bootstrap. These adapters and the
startup SF MAC repair were used in the recorded fixture; this PR does not
represent them as resolved device features.

## Qualification

The Spark4 run on 2026-11-06 executed all 28 selected specs: **24 passed, four
throughput-only failures**. TCP ran both ways on both rails; RDMA completed at
0.39/0.41 Gb/s; both connectivity pings and all four isolation checks passed.
There were no final DOCA flow errors. The raw upstream exit code was 1.
`qualification.json` records source/binary/package identities and limitations.

A startup SF MAC workaround is still required. An earlier intermittent RDMA
completion error and cold-start forwarding transients remain unresolved; the
successful final run is not evidence of reboot stability or full hardware
compatibility. The emulated device does not execute vendor NIC firmware.

The NVIDIA-authored adapters, scripts and documentation in this example use MIT;
see `LICENSE`. The pinned DOCA Platform source remains external and Apache-2.0
licensed. Preparation verifies its original file checksums and changes only the
external working copy; it does not relicense upstream code. Keep that project's
licenses and notices with any distributed adapted source or binaries. Historical
qualification records remain evidence of the earlier runner, not proof that this
revision has been qualified against hardware.

## Separate Nico ASTRA qualification

On 2026-11-09 the retained two-host Nico/ASTRA lab passed bidirectional HTTP and
full-MTU ICMP over BF4 and all eight CX9/Weave PF pairs, including 48/48 packets
after convergence. These were custom tenant probes against Nico-created
attachments, not this upstream suite. They do not update `qualification.json`
or establish RDMA, isolation, performance or cold-install acceptance for a new
candidate. The configuration and evidence are tracked in
[Nico lab MR #11](https://github.com/NVIDIA/vmctl-examples/pull/11); device fixes
are in [library MR #43](https://github.com/NVIDIA/vmctl-library/pull/43).
