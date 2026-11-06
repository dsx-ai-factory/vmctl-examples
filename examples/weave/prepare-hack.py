#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Prepare an isolated copy of the pinned upstream tests with domain-0 wiring."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

REVISION = "e79ad3078c9a9051ec41d3512d57c66ceab585ff"
TOPOLOGY = Path("test/utils/vpc/topology/bf4/bf4.go")
ORIGINAL_SHA256 = "d300a896c6e94c0f61d69680fa1e8487775d0cd45384b8add4f97c6b09c8869c"
REPORTING = Path("test/e2e/e2e_suite_test.go")
REPORTING_SHA256 = "deae55afb632fca9439f51913025bfa261fd03864a4ea36f71882d5e3fdf4d7d"


def prepare(source, output, dry_run_reporting_fix=False):
    source, output = source.resolve(), output.resolve()
    if output.is_relative_to(source):
        raise ValueError("output must be outside the original source tree")
    if output.exists():
        raise ValueError(f"output already exists: {output}")
    original = (source / TOPOLOGY).read_bytes()
    if hashlib.sha256(original).hexdigest() != ORIGINAL_SHA256:
        raise ValueError(f"BF4 topology does not match source pin {REVISION}")
    reporting = None
    if dry_run_reporting_fix:
        reporting = (source / REPORTING).read_bytes()
        if hashlib.sha256(reporting).hexdigest() != REPORTING_SHA256:
            raise ValueError(f"reporting hooks do not match source pin {REVISION}")
    patch = Path(__file__).with_name("upstream-domain0.patch")
    shutil.copytree(source, output, ignore=shutil.ignore_patterns(".git"))
    subprocess.run(["patch", "--batch", "--fuzz=0", "-p1", "-i", str(patch)],
                   cwd=output, check=True, stdout=sys.stderr)
    expected = original.replace(b'PCIAddress:           "0001:01:00.0",',
                                b'PCIAddress:           "0000:02:00.0",')
    actual = (output / TOPOLOGY).read_bytes()
    if expected == original or actual != expected:
        raise ValueError("patch changed more than the second rail PCI address")
    expected_files = {TOPOLOGY: expected}
    if reporting is not None:
        reporting_patch = Path(__file__).with_name("upstream-dry-run.patch")
        subprocess.run(["patch", "--batch", "--fuzz=0", "-p1", "-i", str(reporting_patch)],
                       cwd=output, check=True, stdout=sys.stderr)
        expected_reporting = reporting
        for hook in ("ReportBeforeEach", "ReportAfterEach"):
            declaration = f"var _ = {hook}(func(spec SpecReport) {{\n".encode()
            guard = declaration + b"\tconfig, _ := GinkgoConfiguration()\n\tif config.DryRun {\n\t\treturn\n\t}\n"
            if expected_reporting.count(declaration) != 1:
                raise ValueError(f"expected one {hook} declaration")
            expected_reporting = expected_reporting.replace(declaration, guard)
        expected_files[REPORTING] = expected_reporting
    # Reject extra patched files as well as changes to any test body or threshold.
    source_files = {path.relative_to(source) for path in source.rglob("*")
                    if path.is_file() and ".git" not in path.relative_to(source).parts}
    output_files = {path.relative_to(output) for path in output.rglob("*") if path.is_file()}
    if source_files != output_files:
        raise ValueError("patch changed the source file inventory")
    for candidate in output.rglob("*"):
        if candidate.is_file():
            relative = candidate.relative_to(output)
            expected_content = expected_files.get(relative)
            if expected_content is None:
                expected_content = (source / relative).read_bytes()
            if candidate.read_bytes() != expected_content:
                raise ValueError(f"unexpected patched content: {relative}")
    evidence = {
        "upstreamRevision": REVISION,
        "source": str(source),
        "patchedSource": str(output),
        "testHarnessModified": True,
        "productionServicesModified": False,
        "changedFile": str(TOPOLOGY),
        "changedFiles": [str(path) for path in expected_files],
        "originalSHA256": ORIGINAL_SHA256,
        "patchedSHA256": hashlib.sha256(actual).hexdigest(),
        "patchSHA256": hashlib.sha256(patch.read_bytes()).hexdigest(),
        "secondRailPCI": {"upstream": "0001:01:00.0", "fixture": "0000:02:00.0"},
        "rdmaMinimumAverageGbitPerSecond": 300.0,
        "fullWeaveSuitePassed": False,
    }
    if reporting is not None:
        evidence["dryRunReportingFix"] = {
            "originalSHA256": REPORTING_SHA256,
            "patchedSHA256": hashlib.sha256(expected_reporting).hexdigest(),
            "patchSHA256": hashlib.sha256(reporting_patch.read_bytes()).hexdigest(),
            "scope": "skip reporting callbacks when Ginkgo skips BeforeSuite in dry-run mode",
        }
    (output / "vmctl-domain0-hack.json").write_text(json.dumps(evidence, indent=2) + "\n")
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="original pinned doca-platform source tree")
    parser.add_argument("output", type=Path, help="new directory for the patched test source")
    parser.add_argument("--dry-run-reporting-fix", action="store_true",
                        help="also guard upstream reporting hooks during Ginkgo dry runs")
    args = parser.parse_args()
    try:
        result = prepare(args.source, args.output, args.dry_run_reporting_fix)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot prepare BF4 topology workaround: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
