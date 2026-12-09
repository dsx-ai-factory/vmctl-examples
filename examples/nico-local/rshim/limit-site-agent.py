#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Bound site-agent activity concurrency in the external pinned NICo source."""
from pathlib import Path
import sys


def apply(path):
    source = path.read_text()
    marker = '\t\tworker.Options{\n\t\t\tWorkflowPanicPolicy: worker.FailWorkflow,'
    replacement = ('\t\tworker.Options{\n'
                   '\t\t\tMaxConcurrentActivityExecutionSize: 2,\n'
                   '\t\t\tWorkflowPanicPolicy: worker.FailWorkflow,')
    if source.count(marker) != 1:
        raise ValueError('pinned site-agent worker options changed')
    path.write_text(source.replace(marker, replacement, 1))


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2:
            raise ValueError('usage: limit-site-agent.py NICO_SOURCE')
        apply(Path(sys.argv[1]) / 'rest-api/site-agent/pkg/components/managers/workflow/orchestrator.go')
    except (OSError, ValueError) as error:
        sys.exit(f'Cannot limit site-agent concurrency: {error}')
