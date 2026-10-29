<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# DPF test scope

The current example installs the unchanged stock NVIDIA BFB through RShim.
Results from the removed repository-OS/Redfish workflow do not qualify this
workflow.

| Check | Result |
|---|---|
| Two-DPU stock-BFB provisioning and DPF Ready | Passed before promotion to the main example |
| Verified external host/DPU reboots | Passed in the same provisioning run |
| Installed OS, cloud-init and authenticated RShim serial recovery | Passed on both DPUs |
| Cleanup | All six test VMs removed |
| Optional `run-core.sh` upstream cases | Not rerun for this example |
| Live run after directory promotion | Pending |
| Cross-release DMS upgrade, RDMA traffic and hardware performance | Outside this example's qualification |

`run-core.sh` keeps upstream readiness and lifecycle assertions and requires
all selected cases to pass without skips. The core repository's separate RShim
acceptance results are not evidence that this example's optional suite ran.
See [runner setup](README.md) and [validation](../VALIDATION.md).
