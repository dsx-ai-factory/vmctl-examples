#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Run the authored caller and require the fixture HCA's actual PCI/GUID identity."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


def validate_report(report, expect_pci, expect_guid):
    if report.get('schema_version') != 1 or report.get('authored_caller') is not True or report.get('upstream_revision') != 'bec20b3d352c7f2afef2a6109f6ac24f5b36aa5a' or report.get('function') != 'carbide_host_support::hardware_enumeration::discovery_ibs':
        raise ValueError('Caller provenance mismatch')
    matches = [entry for entry in report['interfaces'] if entry['pci_slot'] == expect_pci]
    if len(matches) != 1 or matches[0]['guid'] != expect_guid or matches[0]['vendor'].lower() != 'mellanox technologies':
        raise ValueError('Unchanged NICo discovery did not report exactly one matching fixture HCA: ' + json.dumps(report))


def check(device, expect_pci, expect_guid):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', device):
        raise ValueError('Invalid RDMA device name')
    if not re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]', expect_pci):
        raise ValueError('Expected PCI address must use full lowercase domain:bus:slot.function')
    if not re.fullmatch(r'[0-9a-f]{16}', expect_guid):
        raise ValueError('Expected node GUID must contain 16 lowercase hexadecimal digits')
    hca = Path('/sys/class/infiniband') / device
    pci = (hca / 'device').resolve(strict=True)
    actual_guid = (hca / 'node_guid').read_text().strip().replace(':', '').lower()
    if pci.name != expect_pci or actual_guid != expect_guid:
        raise ValueError('Fixture PCI/GUID identity differs from the explicit expected values')
    vendor = (pci / 'vendor').read_text().strip()
    identity = (pci / 'device').read_text().strip()
    subclass = (pci / 'class').read_text().strip()
    if (vendor, identity, subclass) != ('0x15b3', '0x1017', '0x020700'):
        raise ValueError(f'Unexpected emulated HCA PCI identity: {(vendor, identity, subclass)}')
    raw = subprocess.run(['/opt/upstream/nico/bin/ib-discovery'], check=False,
                         capture_output=True, text=True, timeout=30)
    if raw.returncode:
        raise ValueError(f'NICo caller exited {raw.returncode}; stdout: {raw.stdout}; stderr: {raw.stderr}')
    report = json.loads(raw.stdout)
    validate_report(report, expect_pci, expect_guid)
    report.update(status='passed', scope='authored caller of unchanged upstream discovery; not controller qualification',
                  expected_pci=expect_pci, expected_node_guid=expect_guid, rdma_device=device,
                  source_stderr=raw.stderr)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', required=True)
    parser.add_argument('--expect-pci', required=True)
    parser.add_argument('--expect-guid', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.device, args.expect_pci, args.expect_guid), indent=2))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(status='failed', scope='authored NICo discovery caller', error=str(error)), indent=2))
        sys.exit(1)
