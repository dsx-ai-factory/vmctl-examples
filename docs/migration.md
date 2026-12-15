<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Migration plan

## NICo local stock BFB and BMC

Remove `NICO_LOCAL_BFB_MODE=repository` and `NICO_LOCAL_DPU_BMC=simulated`.
Follow the [firmware and host prerequisites](../examples/nico-local/README.md)
before rebuilding. Existing `nico-local-dpf/bmc-rshim` images are unused.
Keep them if older labs still depend on them.

The stock DPU BMC has no outbound network access or modeled DPU power
connection. A Redfish reset does not prove that the DPU restarted. Full
provisioning and forced restarts still need validation on this board.
The host BMC continues to use the mock. Consumers that vendor
`examples/nico-local/src/bmc-proxy` can retain their copy from `8090c355`
until they migrate to the stock board and its firmware requirements.

## Constraint

Keep core unchanged until people have migrated. Copy and validate examples here before any later proposal to remove their original versions. Do not create forwarding changes, deprecation edits, or CI dependencies in core during this phase.

## Proposed review sequence

1. **Establish scope and migration gates (documented here).** Document ownership and current source coupling.
2. **Add independent dependency and test tooling.** Define supported core releases and immutable library inputs using existing vm interfaces. Adapt the example harness for this checkout. Keep test fixtures local. Do not introduce stack YAML fields.
3. **Import BMC Redfish.** Use it as a bounded first consumer of base images, BMC appliances, and packaged device/firmware dependencies where needed. Document build, startup, verification, and teardown.
4. **Import NICo-local.** Include topology, example-specific images, scripts, configuration, and tests. Move example-only NICo lab configuration here; consume reusable NICo/BMC/DPU components from vmctl-library and generic ToR images from core.
5. **Import DPF.** Include topology, configuration, provisioning, validation documentation, and example-specific child images. Consume packaged library devices and firmware. Consolidate reusable guest helpers in library where appropriate.
6. **Verify migration and publish adoption instructions.** Reproduce the documented paths from independent checkouts and record known limitations, architecture requirements, and cleanup behavior. Core removal remains out of scope.

Each executable import must record exact source provenance and any local source changes, preserve attribution, and exclude generated images, manifests, private state, credentials, and fetched dependency trees.

## Dependency findings from the current checkout

- NICo `prepare.sh` directly selects and builds core roots and library ToR, BMC, DPU, NICo dependency, payload, control-plane, and lab recipes.
- NICo enrollment, tenant configuration, and CNI installation invoke scripts under `library/nico/lab/build`. These require file-level ownership decisions rather than path substitutions.
- DPF `build.sh` directly builds base and library images, calls library source-staging scripts, compiles guest helpers, builds the mlx5 UEFI ROM, and builds mlx5 and power/reset device packages from core source paths.
- DPF scripts contain unconditional `--no-cache` builds and host compilation of image-owned binaries. Adapt copied workflows to normal caching and compilation inside self-contained recipes; do not change the originals in core.
- NICo and DPF helper Go code directly imports core internal packages, including diagnostics and installer-media code. Independent modules need supported dependencies or locally owned implementations.
- Shared example test support, Just recipes, and CI currently assume the core checkout. Carry only the needed harness behavior and give each example independent cleanup ownership.

## Acceptance gates

- A fresh clone works with installed compatible `vm` and published dependencies; sibling source checkouts are optional.
- Required immutable inputs and supported core versions are recorded and retrievable. Do not invent unverified artifact digests.
- Default namespace remains `nvcr.io/0494871591892252/devtech-core`; source relocation alone does not rename artifacts.
- All host files consumed by an image recipe are staged inside that image's `build/` directory. Compile image-owned binaries in the recipe after cache lookup.
- Each example validates its documented behavior and cleans up every VM it creates, including failure paths.
- Host VM operations use the installed client matching the daemon; workflows depending on unpublished core behavior remain explicitly gated on disposable outer-VM testing.
- Documentation distinguishes tested behavior from intended or unvalidated behavior.
- No edits to core, automatic publication, or competing mutable artifact writers are needed for adoption.

## Initial copy versus subsequent adaptation

This PR copies the selected source trees without changing their behavior. The sequence above describes follow-up adaptation and validation, not work claimed complete by this import. Core paths and internal-package imports remain unresolved. No root core module, base OS images, core bootstrap services, core CI, or core build tooling is copied. Core is unchanged.

## Native DPU consumption

NICo-local uses the stock NVIDIA BFB over RShim. Remove the old `NICO_LOCAL_BFB_MODE=repository` setting. The lab builds a blank target disk and installs the bundle during provisioning.

DPF no longer compiles/replaces Scout or DPU firmware/hardware binaries in its child build. Its installer-media/BMC artifact tooling remains separate. Runtime-specific regression tests moved to library; example tests retain topology, parent-contract, flavor, and bootstrap-consumption checks. Shared runtime now includes the NICo-local RDMA namespace setup and IPv6-capable firmware status path. No stack schema fields change.

The parent and child changes are coupled and must be adopted together. Existing cross-repository build tooling and device-package dependencies remain migration work; the changes are not a claim of an independently qualified end-to-end deployment.

## Source-submodule adoption

Recursive clones record the pinned source dependencies. See
[source dependencies](source-dependencies.md). Direct checkout builds still
require dependency-path fixes; a recursive clone alone does not establish
build or deployment acceptance.
