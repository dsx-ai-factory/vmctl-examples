<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Security policy

## Supported versions

Before the first public release, security fixes land on `main`. After 1.0, the
latest 1.x release receives security fixes. Older minors may require upgrading
to the latest 1.x release; support for a superseded line is announced in its
release notes rather than implied indefinitely.

## Reporting a vulnerability

Report suspected vulnerabilities through
[NVIDIA Product Security](https://www.nvidia.com/en-us/security/report-vulnerability/).
Do not open a public issue or pull request with vulnerability details.

Include the affected examples revision and example path, the pinned library
and core revisions, and the vmctl version from `vm version --format json`.
Describe the host distribution and architecture, impact, prerequisites, and the
smallest safe reproduction. Sanitize stack manifests, configuration, and logs
before including them in a report.

Do not attach registry credentials, SSH private keys, VM disks, state databases,
or other sensitive data unless a protected transfer has been arranged through
the private reporting channel.

The maintainers will coordinate validation, remediation, release notes, and
disclosure through NVIDIA Product Security. This policy does not promise a fixed
response or remediation deadline.
