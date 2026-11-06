#!/usr/bin/env python3
"""Prepare the pinned public Weave tests without changing their assertions."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('domain0', HERE / 'prepare-hack.py')
domain0 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(domain0)
PATCHES = {
    'runner.patch': ('test/e2e/weave_physical_test.go', 'f61771c7ddf4e80bcfb852bc200d9a396b480a6c114bdb3ef05b67b474051c16'),
    'traffic-order.patch': ('test/utils/remotehost/traffic.go', '41a5149fa66118d985cd873d0b167445ca4dcf173b40b6e9317c5cb1f1de749d'),
    'reuse.patch': ('test/e2e/e2e_suite_test.go', domain0.REPORTING_SHA256),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(source, output):
    for name, (target, expected) in PATCHES.items():
        if digest(source / target) != expected:
            raise ValueError(f'upstream source mismatch: {target}')
    domain0.prepare(source, output)
    records = []
    for name, (target, expected) in PATCHES.items():
        patch = HERE / 'patches' / name
        subprocess.run(['patch', '--batch', '--fuzz=0', '--no-backup-if-mismatch', '-p1', '-i', str(patch)], cwd=output, check=True)
        records.append({'file': target, 'originalSHA256': expected, 'patchedSHA256': digest(output / target), 'patchSHA256': digest(patch)})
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
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        p.exit(1, str(e) + '\n')
