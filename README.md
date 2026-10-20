<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# vmctl-examples

Complete labs built with vmctl and reusable vmctl-library components.

This repository is being established alongside [vmctl](https://github.com/NVIDIA-dev/vmctl) and [vmctl-library](https://github.com/NVIDIA-dev/vmctl-library). It contains initial source copies of NICo-local, DPF, and BMC Redfish, including their tests and shared example test support. The copied workflows still depend on core/library paths and packages and are not yet independently runnable. Existing examples in core remain the supported path during migration.

## Initial scope

| Example | Intended location | Ownership |
| --- | --- | --- |
| NICo local lab | `examples/nico-local/` | Topology, lab-specific child images, enrollment, tenant configuration, validation, cleanup |
| Standalone DPF lab | `examples/dpf/` | Topology, DPF configuration, lab-specific child images, provisioning, validation, cleanup |
| BMC Redfish lab | `examples/bmc-redfish/` | End-to-end BMC demonstration consuming library appliances |

Product images, devices, and firmware belong in vmctl-library. Base OS and generic DHCP/NAT/PXE/ToR images remain in core. Minimal tutorials for core features remain in vmctl: getting started, network services, port publishing, PXE, network links, pairing, and volumes. The disposition of `k8s-vm-runtime` and `ubuntu-worker` remains open and is excluded from the initial imports.

## Usage contract

Each migrated example must identify supported `vm` versions, host prerequisites, immutable image/device/firmware dependencies, expected resource needs, execution steps, validation, and cleanup. Normal execution must not require core or library source checkouts. Explicit local development overrides may be supported separately.

Examples use `vm` from PATH. Each image recipe owns a self-contained `build/` context. Preserve existing stack YAML semantics and logical artifact names during extraction.

See [the migration plan](docs/migration.md) and [the source-copy review](docs/initial-pr.md).

## Source-copy status

See [the import manifest](docs/import-manifest.json) for file hashes and executable flags. Source files are copied without behavioral changes from the local working tree; the manifest does not assert that the snapshot matches a committed core revision. Generated VM images, caches, and ignored build inputs are excluded. Binary device test fixtures are retained. No build, boot, publication, or migration-completion claim is made by this import.
