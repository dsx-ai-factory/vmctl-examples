<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Upstream DPF test inputs

The main [DPF example](../README.md) uses HostAgent and RShim to install the
unchanged NVIDIA BFB. These helpers build the runner and service images from
DPF's pinned source version in [versions.env](../versions.env). They do not
publish images; `configure.sh` imports them into the disposable lab registry.

## Prepare the runner and service images

On the native ARM64 build host, with Go and Docker available, use new output
directories outside the source tree:

```sh
bash examples/dpf/test-configs/build-runner.sh /var/tmp/dpf-e2e
bash examples/dpf/test-configs/build-images.sh /var/tmp/dpf-e2e /var/tmp/dpf-test-images
```

The runner directory contains the upstream source, static ARM64 `e2e.test`,
version information and checksums. The image directory contains the dummy
service and network-test image archive, image references and checksums.
The lab imports and serves the images during `configure.sh`; no development-host
registry route is required.

## Select a workflow

Build, start and bootstrap the main example, then configure it with the image
archive above. On that fresh configured stack, choose one workflow:

- `provision.sh REBOOT_EVIDENCE_DIRECTORY` installs the BFB on both DPUs, waits
  for DPF Ready and verifies the installed OS through RShim serial login.
- `run-core.sh RUNNER_DIRECTORY [all|core|services] [REBOOT_EVIDENCE_DIRECTORY]`
  lets the upstream suite own provisioning while the external reboot handler
  verifies the required host and DPU reboots.

The `core` group selects SR-IOV device-plugin management and Kubernetes API
variable propagation. The `services` group selects deployment readiness and the
two disruptive bad-configuration service/chain cases. `all` runs both groups;
report checks require every selected case to pass without skips.

The [logging overlays](logging/) are used by `bootstrap.sh` to configure Loki
and OpenTelemetry in the management cluster. They remain part of the main
workflow, with ephemeral lab storage.

Collect diagnostics before teardown, including after failures. Follow the
[main example's commands](../README.md) and [validation scope](RESULTS.md).
Cross-release DMS upgrades, VPC, multi-cluster and hardware performance profiles
are not provided by this example.
