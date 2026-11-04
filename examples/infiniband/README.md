<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# InfiniBand guest fixtures

The two-guest fixture attaches stock Linux mlx5 drivers to the emulated
InfiniBand cable and uses stock OpenSM and verbs tools. Start with the
[library guide](https://github.com/NVIDIA-dev/vmctl-library/blob/main/docs/user/infiniband.md)
for the supported model and baseline build/run instructions.

The [upstream compatibility workflow](upstream/README.md) adds pinned,
unchanged perftest, rdma-core Pyverbs, and Google rdma-unit-test profiles,
with explicit test inventories, raw result evidence, and owned cleanup.
These selected profiles supplement the existing fixture's integrity,
failure, isolation, and lifecycle tests; they are not full upstream-suite
or InfiniBand conformance certification.
