<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Upstream DPF test inputs

The main [DPF example](../README.md) uses HostAgent and RShim to install the
unchanged NVIDIA BFB. These helpers build the runner and service images from
DPF's pinned source version in [versions.env](../versions.env). They do not
publish images; `configure.sh` imports them into the disposable lab registry.

## Prepare the runner and service images

On the native ARM64 build host, with Go, Docker and Python with PyYAML available,
enter the [source workspace](../../../docs/source-dependencies.md) with a core
checkout containing `devices/rshim/guest/`, then use new output
directories outside the source tree:

```sh
bash examples/dpf-doca/test-configs/build-runner.sh /var/tmp/dpf-e2e
bash examples/dpf-doca/test-configs/build-images.sh /var/tmp/dpf-e2e /var/tmp/dpf-test-images
```

The runner directory contains the upstream source, static ARM64 `e2e.test`,
version information and checksums. The image directory contains the two
source-built DPF service images plus `docker.io/library/registry:2.8.3` and
`docker.io/alpine/socat:1.8.0.3`, pulled for ARM64 during the build. Image
references and archive checksums are recorded alongside `images.tar`.

The builder also layers the pinned, patched RShim daemon onto the released
HostAgent image selected by DPF's own release defaults. It builds a derivative
operator image that changes only `dmsImage` in `/etc/dpf-defaults.yaml`.
The selected DMS version must match `versions.env`; other component images and
release defaults are preserved. Both derivative images are included in
`images.tar`; `dms-image.tar` contains only the DMS image for worker import.
The complete core guest build inputs are staged under the output directory
before Docker builds, so changing the revision or patch invalidates its layer.
No daemon binary is compiled on the development host.

Rebuild archives created before these infrastructure and RShim images were included.
`configure.sh` imports the archive and checks for both images before starting
the registry; a missing-image error names `test-configs/build-images.sh` as the
recovery step. The registry starts from its imported image with
`imagePullPolicy: Never`. The API forwarder's socat image is then published to
the lab registry and used under that reference with `imagePullPolicy: IfNotPresent`.
Its imported image is already cached on the management node. Neither pod requires a
public-registry pull during deployment, and no development-host registry route
is required.
Configuration imports `dms-image.tar` on both workers before selecting the
derivative operator. Its DMS pods use that cached image with `IfNotPresent`;
their initial startup does not depend on worker-side lab-registry trust.

New lab registry certificates are valid for 365 days. Configuration reuses the
existing certificate and key after checking their match, the registry address
SAN, self-trust and at least 24 hours of remaining validity. An incomplete,
invalid or expiring pair stops configuration. Restore the correct pair, or
recreate the disposable lab and DPU flavor: the flavor embeds the public
certificate, so configuration deliberately does not rotate that trust anchor
under installed DPUs.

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
