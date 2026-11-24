#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import hashlib
import json
from pathlib import Path
import sys


def verify(source, binary=None):
    metadata = source / 'vmctl-weave-runner.json'
    meta = json.loads(metadata.read_text())
    assert meta['upstreamRevision'] == 'e79ad3078c9a9051ec41d3512d57c66ceab585ff'
    assert meta['assertionsChanged'] is False and meta['thresholdsChanged'] is False
    expected = {'test/e2e/weave_physical_test.go', 'test/utils/remotehost/traffic.go',
                'test/e2e/e2e_suite_test.go', 'test/utils/vpc/topology/bf4/bf4.go'}
    assert {x['file'] for x in meta['files']} == expected
    for record in meta['files']:
        assert hashlib.sha256((source / record['file']).read_bytes()).hexdigest() == record['patchedSHA256'], record['file']
    if binary:
        stamp = json.loads(Path(str(binary) + '.json').read_text())
        assert stamp['binarySHA256'] == hashlib.sha256(binary.read_bytes()).hexdigest()
        assert stamp['runnerMetadataSHA256'] == hashlib.sha256(metadata.read_bytes()).hexdigest()


if __name__ == '__main__':
    verify(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
