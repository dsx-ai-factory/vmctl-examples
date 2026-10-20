<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Import lab examples and consume the shared native DPU runtime

Copy NICo-local, DPF, and BMC Redfish into vmctl-examples while leaving core unchanged. Product components belong to vmctl-library; generic ToR/FRR and bootstrap networking stay in core.

NICo-local and DPF now inherit the complete native DPU runtime from the companion vmctl-library PR #1. Each 148-line child recipe contains build metadata, deployment defaults, a small hook into the shared first-boot implementation, and lab debug policy. Remove duplicated Kubernetes/DOCA installers, native runtime scripts/services, and software-stack cleanup. DPF no longer compiles or overwrites Scout/firmware/hardware binaries when building its DPU child.

Children check the parent's `native-v1` marker before applying configuration. Rebuild the library parent first; the two PRs must be adopted together. Runtime implementation tests move into library, while topology, flavor, deployment-default, and parent-contract checks remain with examples. No stack YAML schema changes are introduced.

Validation: both child HCL recipes parse; consumer, Spark topology, control-plane routing, firmware-status delegation, and selected topology/bootstrap shell tests pass. Python/shell syntax checks pass. New consumer regression checks fail against the old recipes. See `docs/import-validation.md` for details.

Existing cross-repository build/dependency migration work remains. No standalone image build, VM boot, live qualification, or artifact publication was performed. Core and current deployments are unchanged. Original import hashes remain provenance records, with subsequent changes annotated.
