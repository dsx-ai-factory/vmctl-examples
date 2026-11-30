#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Prepare the pinned public Weave tests without changing their assertions."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('domain0', HERE / 'prepare-hack.py')
domain0 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(domain0)
TRANSFORMS = {
    'runner': ('test/e2e/weave_physical_test.go', 'f61771c7ddf4e80bcfb852bc200d9a396b480a6c114bdb3ef05b67b474051c16'),
    'traffic-order': ('test/utils/remotehost/traffic.go', '41a5149fa66118d985cd873d0b167445ca4dcf173b40b6e9317c5cb1f1de749d'),
    'reuse': ('test/e2e/e2e_suite_test.go', domain0.REPORTING_SHA256),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_once(pattern, replacement, source):
    result, count = re.subn(pattern, replacement, source, flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f'expected one transformation site, got {count}')
    return result


def transform(name, source):
    if name == 'runner':
        return replace_once(r'^(.*\bDescribe\("Weave Physical testcases",[^\n]*\bOrdered)(?=,\s*func\b)',
                            lambda match: match[0] + ', ContinueOnFailure', source)
    if name == 'reuse':
        guard = ('\tif os.Getenv("WEAVE_REUSE_PROVISIONED") == "1" '
                 '&& isGinkgoLabelApplied(Domain.WeavePhysical) {\n\t\treturn true\n\t}\n')
        return replace_once(r'^(func\s+skipProvisioning\s*\(\)\s*bool\s*\{\n)',
                            lambda match: match[0] + guard, source)
    if name == 'traffic-order':
        lines = source.splitlines(keepends=True)
        measurement = [i for i, line in enumerate(lines)
                       if re.search(r'\breverseResult\s*:=', line)]
        assertion = [i for i, line in enumerate(lines)
                     if re.search(r'\bAnalyzeIperfResults\(\s*forwardResult\b', line)]
        if len(measurement) != 1 or len(assertion) != 1 or measurement[0] <= assertion[0]:
            raise ValueError('expected reverse measurement after forward assertion')
        reverse = lines.pop(measurement[0])
        # The removed measurement leaves only separator whitespace behind.
        while measurement[0] > 0 and not lines[measurement[0] - 1].strip():
            lines.pop(measurement[0] - 1)
            measurement[0] -= 1
        position = assertion[0]
        lines.insert(position, reverse)
        lines.insert(position + 1,
                     '\tGinkgoWriter.Printf("Continuation runner measured forward=%g reverse=%g '
                     'bits/sec before unchanged threshold assertions\\n", '
                     'forwardResult.End.SumSent.BitsPerSecond, reverseResult.End.SumSent.BitsPerSecond)\n')
        return ''.join(lines)
    raise ValueError(f'unknown transformation: {name}')


def prepare(source, output):
    for name, (target, expected) in TRANSFORMS.items():
        if digest(source / target) != expected:
            raise ValueError(f'upstream source mismatch: {target}')
    domain0.prepare(source, output)
    records = []
    for name, (target, expected) in TRANSFORMS.items():
        path = output / target
        path.write_text(transform(name, path.read_text()))
        records.append({'file': target, 'originalSHA256': expected,
                        'patchedSHA256': digest(path), 'transformerSHA256': digest(Path(__file__))})
    meta = {'upstreamRevision': domain0.REVISION, 'assertionsChanged': False, 'thresholdsChanged': False, 'files': records}
    meta['files'].append({'file': str(domain0.TOPOLOGY), 'patchedSHA256': digest(output / domain0.TOPOLOGY)})
    (output / 'vmctl-weave-runner.json').write_text(json.dumps(meta, indent=2) + '\n')
    return meta


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source', type=Path)
    p.add_argument('output', type=Path)
    a = p.parse_args()
    try:
        print(json.dumps(prepare(a.source.resolve(), a.output.resolve()), indent=2))
    except (OSError, ValueError) as e:
        p.exit(1, str(e) + '\n')
