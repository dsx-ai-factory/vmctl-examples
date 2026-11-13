<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->

# Repository instructions

## Licensing

- First-party source must be MIT licensed. Use MIT SPDX headers and keep LICENSE files and licensing documentation consistent.
- Do not vendor non-MIT source, copied upstream build files, or patches containing non-MIT upstream source in context or removed lines. This includes Apache-2.0 and GPL source.
- Keep separately licensed upstream code in external dependencies. Pin fetched source to an immutable revision and verify downloaded archives with a checksum. Keep fetched source and generated build output out of commits; preserve applicable upstream licenses and notices in distributed artifacts.
- Implement integration through original MIT-licensed adapters or transformation scripts without embedding non-MIT upstream source. Transforming upstream code does not relicense the resulting output.
- Never resolve a licensing mismatch by replacing a third-party copyright or license header. Check provenance, then externalize or replace the affected material with original code.
- Before proposing changes for review, check new and modified source headers, module LICENSE files, dependency notices, and licensing documentation together.
