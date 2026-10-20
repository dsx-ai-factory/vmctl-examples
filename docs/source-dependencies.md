<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: Apache-2.0
-->

# Pinned source dependencies

This repository pins library at `deps/vmctl-library`; library pins core at `deps/vmctl`.
Submodule gitlinks select exact commits, not moving branches. GitHub SSH access
to each private repository is required. No unrelated sibling checkout is needed.

```sh
git clone --recurse-submodules git@github.com:NVIDIA-dev/vmctl-examples.git
cd vmctl-examples
# For an existing checkout, initialize the recorded commits:
git submodule update --init --recursive
```

## Build and test workspace

`./source-workspace -- COMMAND ...` prepares a local `.source-workspace/` and
runs COMMAND there. With no command it prints the working directory. The tree
contains pinned core sources with library-owned directories replaced by the
library checkout, followed by the consumer's current sources. Local source
edits are included. Deleted files in owned directories stay deleted.

The library owns `library/bmc`, `library/dpu`, `library/nico`, `devices/mlx5`,
and `devices/power_reset_controller`. Core supplies the module/SDK, base images,
generic network appliances, build tooling, and remaining shared helper sources.
The examples repo replaces its three imported lab trees. The standalone
NICo-Netris repo replaces `examples/nico-netris` and runs commands from there.
Its user-facing source layout remains at the repository root.

This composition is an interim compatibility layer for monorepo-oriented
scripts. It does not change the core checkout or require library to depend on
an example repository. Shared helpers still sourced from core can be extracted
later. Device module replacements resolve inside the composed core module tree.

```sh
./source-workspace -- python3 examples/nico-local/tests/dpu-image/test.py
./source-workspace -- bash examples/nico-local/prepare.sh
./source-workspace -- bash examples/dpf/build.sh
```

These commands still require the documented architecture, host resources,
external/vendor inputs, and compatible installed `vm` and daemon. Build parent
images before their children. `source-workspace` does not start a daemon, install
a client, build missing parents automatically, fetch new commits, disable caches,
or publish artifacts. Existing deployment and cleanup requirements still apply.
Use recipe paths relative to the workspace, not absolute paths into the original
checkout. Execute commands using the installed `vm` from PATH.

## Refresh and local development

Edit source files in this checkout, then rerun `source-workspace`. It refreshes
managed source files and removes source files deleted upstream. Generated inputs,
image outputs, and logs are preserved across refreshes. A file-hash manifest
records the composed source contents. A lock prevents refresh while a command
is using the workspace. Do not edit generated source copies; use the owning repo.
The workspace is ignored and can be recreated. Removing it also removes its
local outputs and logs; it does not tear down VMs.

Dependency updates are explicit reviewed gitlink changes. Do not use automatic
submodule branch tracking or `update --remote` in build workflows. When the
library pin changes, initialize its nested core pin recursively too.

For library development only, `VMCTL_LIBRARY_SOURCE=/absolute/path/to/library`
selects an explicit local checkout in place of the pinned library. Its own
`deps/vmctl` must be initialized. This override is not needed for normal use.

## Acceptance boundary

A recursive clone must provide all repository-owned source dependencies.
Published/versioned artifacts are a future optimization, not an adoption gate.
Thin example child recipes may remain duplicated. Recipe-owned inputs must still
be staged within their build contexts; this workspace is not an exception to that
rule. Existing context violations and live build/boot qualification remain
separate migration work. Host-only tests do not establish forwarding acceptance.

## Setup validation

The workspace composition tests cover ownership precedence, deleted files,
source refresh, output preservation, executable permissions, and unsafe output
paths. DPU source staging was exercised using the actual pinned core helper;
the complete library DPU host-only suite and both thin-child contract tests pass.
The four previously failing NICo-Netris build-input tests now pass.

NICo-Netris's demo suite reaches 214 tests with one failure: the startup test
expects an initialized marker that the imported library first-boot hook does
not yet create. The additional controller/switch suites run 78 tests with one
skip and no failures. This is a shared-source version compatibility gap to
resolve separately; the source setup does not hide it. The controller-input
suite also exposes a missing `configure-controller.py` in the selected core
revision (two tests pass, one errors). NICo-Netris therefore still needs the
shared changes from its original core PR integrated or pinned before its full
controller build can succeed. No image builds, VM
operations, publication, or live forwarding qualification were performed.
