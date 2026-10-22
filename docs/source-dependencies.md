<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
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

The [library](https://github.com/NVIDIA-dev/vmctl-library) is pinned at `deps/vmctl-library`, with vmctl pinned at
`deps/vmctl-library/deps/vmctl`.

Follow the selected component or lab's instructions for its required images,
commands, and validation scope. Having the dependency sources present does not
establish that an image builds or that a lab starts successfully.
