<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Continuous integration

The required CI workflow checks source-workspace composition and the example
test catalog, then validates and runs the host-safe example test workflows on
pull requests, merge queues, and pushes to `main`. It installs `vm` from the
pinned core source into the runner's PATH for tests that need the command. It
does not start VMs or build images.

Core and Library are public source dependencies. Checkout uses the recorded
submodule commits recursively over HTTPS with the standard read-only
`GITHUB_TOKEN`. No cross-repository personal access token or
`VMCTL_CI_READ_TOKEN` secret is needed, including for fork pull requests.
Credentials are not retained in Git configuration.

The workflow tests the pinned public Core source rather than a moving branch
or an unpinned binary download. A published binary alone does not provide the
SDK and source files required by these checks.
