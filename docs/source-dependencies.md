<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Get the sources

Install vmctl first by following the vmctl
[host setup guide](https://github.com/NVIDIA-dev/vmctl/blob/main/docs/user/installation.md).

Clone [examples](https://github.com/NVIDIA-dev/vmctl-examples) with its pinned [library](https://github.com/NVIDIA-dev/vmctl-library) and vmctl dependencies:

```sh
git clone --recurse-submodules git@github.com:NVIDIA-dev/vmctl-examples.git
cd vmctl-examples
```

For an existing checkout, initialize its recorded dependency commits:

```sh
git submodule update --init --recursive
```

The [library](https://github.com/NVIDIA-dev/vmctl-library) is pinned at
`deps/vmctl-library`, and vmctl is pinned directly at `deps/vmctl`. The core pin
includes the current native device SDK and startup/recovery fixes. Library owns
the mlx5 and RShim devices, including RShim's pinned userspace daemon build
inputs in `devices/rshim/guest/`. The library pin also includes the BF4/CX9
profiles and shared model used by the Nico ASTRA checkpoint.

`./source-workspace -- COMMAND ...` composes these pins with the example sources
and runs the command in `.source-workspace/`. The direct core pin takes precedence
over the library's nested core dependency, including when `VMCTL_LIBRARY_SOURCE`
selects another library checkout. Edit the owning sources and rerun the wrapper
to refresh generated copies; keep image outputs and logs in the workspace.

For development, `VMCTL_CORE_SOURCE` selects an explicit core checkout without
changing either recorded submodule pin:

```sh
VMCTL_CORE_SOURCE=/absolute/path/vmctl ./source-workspace bash
```

The RShim DMA image integration requires the Library-owned device and matching
`devices/rshim/guest/` source/build inputs. Keep them together when selecting a
development checkout. Core supplies the SDK and build tools; Library supplies
RShim and mlx5. Both source checkouts are checked before a child command starts.

The wrapper holds the workspace lock until its command or shell exits, so
another invocation cannot replace files underneath an active command. A second
invocation fails promptly with a workspace-in-use message. Reuse the existing
shell, or exit it before invoking `source-workspace` again.

Follow the selected component or lab's instructions for its required images,
commands, and validation scope. Having the dependency sources present does not
establish that an image builds or that a lab starts successfully.
