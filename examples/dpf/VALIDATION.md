<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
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

The relocation and subsequent review fixes have not had another live provisioning run. These results do not
qualify the optional upstream cases in `run-core.sh`, cross-release DMS upgrades,
physical firmware flashing, RDMA traffic or hardware performance. The DPF
networking setup uses kernel OVS and the example CNI adapter; NICo's separate
DOCA/HBN workflow has its own validation status.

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
