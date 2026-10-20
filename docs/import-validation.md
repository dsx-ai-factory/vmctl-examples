<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Import validation

- Verified all 367 copied files against their source and manifest SHA-256 hashes.
- Verified executable flags for all copied files.
- Confirmed the selected core source files remained unchanged during copying.
- Checked 152 shell scripts with `bash -n` and parsed 58 Python files without executing them.
- Did not build Go modules, build images, run VMs, or publish artifacts. Core-relative dependencies remain unresolved.
- Existing documentation may retain links into the original core tree; fixing those links accompanies dependency adaptation.

All checked shell and Python files passed syntax validation.

## Native DPU consumer consolidation

The child-contract suite (2 tests), Spark topology suite (4 tests), control-plane route suite (11 tests), and firmware-status delegation test (1 test) pass. Scout preparation ordering, jumbo topology, native HBN topology, DPF health, and DPF owner-topology shell checks pass. Both child recipes parse as HCL; 63 affected example/test shell scripts and 35 Python files pass syntax checks. The new child-contract tests fail against the pre-consolidation recipes. Runtime-specific tests now live in vmctl-library.

Full cross-repository example testing and live boot/provisioning remain outstanding due to existing source/dependency migration gaps. No VM or deployed image was changed. The parent must be rebuilt with the companion library PR before these children can build.
