<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# vmctl-examples

## Source dependency workflow

Use a recursive clone and `./source-workspace -- COMMAND ...` for source builds.
See [pinned source dependencies](docs/source-dependencies.md) for setup,
commands, prerequisites, and the validation boundary. Published artifacts are
not required for this interim source workflow.

Complete labs built with vmctl and reusable vmctl-library components.

This repository is being established alongside [vmctl](https://github.com/NVIDIA-dev/vmctl) and [vmctl-library](https://github.com/NVIDIA-dev/vmctl-library). It contains initial source copies of NICo-local, DPF, and BMC Redfish, including their tests and shared example test support. The source workspace supplies core/library paths from pinned submodules. Existing examples in core remain available until live qualification and migration are complete.

## Initial scope

| Example | Intended location | Ownership |
| --- | --- | --- |
| NICo local lab | `examples/nico-local/` | Topology, lab-specific child images, enrollment, tenant configuration, validation, cleanup |
| Standalone DPF lab | `examples/dpf/` | Topology, DPF configuration, lab-specific child images, provisioning, validation, cleanup |
| BMC Redfish lab | `examples/bmc-redfish/` | End-to-end BMC demonstration consuming library appliances |

Product images, devices, and firmware belong in vmctl-library. Base OS and generic DHCP/NAT/PXE/ToR images remain in core. Minimal tutorials for core features remain in vmctl: getting started, network services, port publishing, PXE, network links, pairing, and volumes. The disposition of `k8s-vm-runtime` and `ubuntu-worker` remains open and is excluded from the initial imports.

## Usage contract

Each migrated example must identify supported `vm` versions, host prerequisites, pinned source dependencies, expected resource needs, execution steps, validation, and cleanup. A recursive clone supplies library and core sources; unrelated sibling checkouts are not required. Published artifacts can replace these source builds when CD supports them.

Examples use `vm` from PATH. Each image recipe owns a self-contained `build/` context. Preserve existing stack YAML semantics and logical artifact names during extraction.

See [the migration plan](docs/migration.md) and [the source-copy review](docs/initial-pr.md).

## Source-copy status

See [the import manifest](docs/import-manifest.json) for file hashes and executable flags. Source files are copied without behavioral changes from the local working tree; the manifest does not assert that the snapshot matches a committed core revision. Generated VM images, caches, and ignored build inputs are excluded. Binary device test fixtures are retained. No build, boot, publication, or migration-completion claim is made by this import.
