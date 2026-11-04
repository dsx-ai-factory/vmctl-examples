<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Native ARM64 upstream test image

This image runs the same pinned, unchanged Pyverbs and Google tests and the
same pinned Ubuntu perftest package as the [shared compatibility workflow](../README.md).
It requires native Linux ARM64 with KVM and the installed `vm` client matching
the running daemon. Its parent is `infiniband/guest-arm64:latest`.

From the composed source workspace:

```sh
bash examples/infiniband/build.sh
python3 examples/infiniband/upstream/arm64/prepare.py
bash examples/infiniband/upstream/arm64/build.sh
python3 examples/infiniband/upstream/run.py --profile expanded
```

Preparation verifies the archives and the official Bazel 7.2.1 Linux ARM64
binary before placing them inside the self-contained image build directory.
Use `prepare.py --cache /path/to/verified/inputs --offline` to reuse downloaded
inputs. Source hashes, the Bazel lockfile, package versions, and built binary
hashes are retained inside the image. The shared runner records native ARM64
guest identities and checks the same per-case results, allowed skips, and
cleanup requirements as the AMD64 workflow.
