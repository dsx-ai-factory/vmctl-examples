<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Example labs

These labs show what's possible with vmctl: networks of machines, management
controllers, and virtual devices working together. Browse them for ideas, then
adapt a topology to the behavior you want to explore.

Each example includes a runnable starting point. When you want to try one,
follow its setup, verification, and cleanup instructions.

## Choose a lab

| Lab | What you can do |
| --- | --- |
| [NICo local](docs/user/nico.md) | Build a local topology, enroll machines, and configure tenant networking |
| [DPF](docs/user/dpf.md) | Run DPF provisioning and management workflows |
| [BMC Redfish](docs/user/bmc.md) | Exercise an end-to-end BMC and Redfish workflow |

For a smaller introduction to vmctl, start with the core
[first-VM tutorial](https://github.com/NVIDIA-dev/vmctl/blob/main/docs/user/first-vm.md).

## Prepare to run

Follow [source workspace setup](docs/source-dependencies.md) to obtain the
pinned library and core sources. Each lab describes its topology, inputs, and
tested behavior.

Use the installed `vm` command. Run commands from the
source workspace when the guide requires core or library paths. Build parent
images before child images, then follow the lab's startup and validation steps.

## Verify and clean up

Use the checks in the selected lab's guide to verify the behavior you need.
A successful image build alone does not establish that provisioning or network
forwarding works. Each lab records its tested scope and remaining limitations.

Use that lab's cleanup commands when finished. Removing the source workspace
does not stop or remove running VMs.
