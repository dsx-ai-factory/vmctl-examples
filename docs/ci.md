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

Core and library are separate private repositories. Configure the repository
Actions secret `VMCTL_CI_READ_TOKEN` with a read-only GitHub token that can
read this repository, `deps/vmctl-library`, and both recorded `deps/vmctl`
submodules. Checkout uses the recorded commits recursively and does not retain
the token in Git configuration. Rotate the token according to your organization's
credential policy. Pull requests without access to this secret cannot run the
checks.
