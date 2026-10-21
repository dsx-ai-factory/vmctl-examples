<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Prepare the source workspace

The source workspace combines this checkout with its pinned dependencies so
build recipes can find the core SDK, shared tooling, and library components.
This repository pins library at `deps/vmctl-library`, with core nested at
`deps/vmctl-library/deps/vmctl`.

## Get the sources

```sh
git clone --recurse-submodules git@github.com:NVIDIA-dev/vmctl-examples.git
cd vmctl-examples
```

For an existing checkout, initialize its recorded dependency commits:

```sh
git submodule update --init --recursive
```

Use the pinned commits when following a guide. Unrelated sibling checkouts and
published image artifacts are not required.

## Run a command in the workspace

`./source-workspace -- COMMAND ...` prepares `.source-workspace/` and runs the
command there. With no command, it prints the workspace directory. Paths passed
to build tools are relative to this workspace.

For example:

```sh
./source-workspace -- python3 examples/nico-local/tests/dpu-image/test.py
./source-workspace -- bash examples/nico-local/prepare.sh
./source-workspace -- bash examples/dpf/build.sh
```

These are separate operations; choose the command relevant to your guide.
Prepare recipe inputs and build parent images before building children.
The wrapper prepares source files; it does not install vmctl, start a daemon,
or acquire missing parent images. Host-only tests do not verify live VM or
network behavior. Follow the component or lab guide for runtime checks.

## Refresh after editing

Edit files in the owning repository and rerun `source-workspace`. It refreshes
managed source files, includes local edits, and removes deleted source files.
Generated inputs, image outputs, and logs are preserved. A lock prevents a
refresh while a command is using the workspace.

Do not edit the generated source copies. Removing `.source-workspace/` discards
its local outputs and logs, but does not tear down VMs. Use the lab's cleanup
commands before removing resources you no longer need.

For library development, `VMCTL_LIBRARY_SOURCE=/absolute/path/to/library`
selects a local checkout instead of the pinned library. That checkout's
`deps/vmctl` must be initialized. Normal lab use does not require this override.
