#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Fetch the five ARM64, two-host Spark VM images for the existing NICo stack.

This release uses repository BFB with NVLink disabled. Native device builds,
host firmware and a prepared Spark stack.yaml are still required. This script
runs only image catalog and pull commands. VM_BIN may select an installed vm.

Authenticate first (provide the NGC API key on stdin):
  vm image login nvcr.io --username '$oauthtoken' --password-stdin
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

MANIFEST = Path(__file__).resolve().parent / "releases/2026.10.30-arm64-r1.json"
ROLES = {"fabric", "control-plane", "host", "dpu-target", "bmc"}


def load_images():
    images = json.loads(MANIFEST.read_text())["images"]
    if set(images) != ROLES:
        raise ValueError("release manifest must contain exactly the five Spark VM image roles")
    tags = set()
    for role, image in images.items():
        for field in ("digest", "image_hash"):
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", image.get(field, "")):
                raise ValueError(f"release manifest has no valid {field} for {role}")
        if not re.fullmatch(r"nvcr\.io/[A-Za-z0-9._/-]+:[A-Za-z0-9._-]+", image["ref"]):
            raise ValueError(f"invalid registry reference for {role}")
        tag = image["local_tag"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*", tag) or tag in tags:
            raise ValueError(f"invalid or duplicate local tag for {role}")
        tags.add(tag)
    return list(images.values())


def failed(command, result):
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    sys.stderr.write(f"Command failed: {shlex.join(command)}\n")
    raise SystemExit(result.returncode if result.returncode > 0 else 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--state-dir", help="vm state directory; otherwise use vm's normal configuration")
    parser.add_argument("--replace", action="store_true", help="allow existing local tags to move to this release")
    parser.add_argument("--dry-run", action="store_true", help="print commands without invoking vm or the network")
    args = parser.parse_args()
    images = load_images()
    vm = [os.environ.get("VM_BIN") or "vm"]
    if args.state_dir is not None:
        vm += ["--state-dir", args.state_dir]
    pending, conflicts = [], []
    for image in images:
        command = vm + ["image", "layers", image["local_tag"]]
        if args.dry_run:
            print(shlex.join(command))
            pending.append(image)
            continue
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode:
            # Only an unresolved tag means "pull"; permission/corruption errors
            # must not be mistaken for an empty catalog.
            if result.stderr.splitlines()[:1] != ["vm: image not found"]:
                failed(command, result)
            pending.append(image)
            continue
        layers = result.stdout.splitlines()
        if not layers or not all(re.fullmatch(r"sha256:[0-9a-f]{64}", layer) for layer in layers):
            raise ValueError(f"unexpected image layers output for {image['local_tag']}: {result.stdout!r}")
        if layers[-1] == image["image_hash"]:
            print(f"Already present: {image['local_tag']}")
        else:
            conflicts.append(f"{image['local_tag']}: {layers[-1]} != {image['image_hash']}")
            pending.append(image)
    if conflicts and not args.replace:
        raise ValueError("local image tag conflicts; no downloads started:\n  " +
                         "\n  ".join(conflicts) + "\nUse --replace to move these tags to the release.")
    for image in pending:
        remote = image["ref"].rsplit(":", 1)[0] + "@" + image["digest"]
        command = vm + ["image", "pull", remote, "--tag", image["local_tag"]]
        if args.replace:
            command.append("--replace")
        print(shlex.join(command), flush=True)
        if args.dry_run:
            continue
        result = subprocess.run(command, stdout=subprocess.PIPE, text=True)
        if result.returncode:
            sys.stdout.write(result.stdout)
            raise SystemExit(result.returncode if result.returncode > 0 else 1)
        if result.stdout.strip() != image["image_hash"]:
            raise ValueError(f"pulled hash for {image['local_tag']} differs from release: {result.stdout.strip()!r}")
        print(f"Verified: {image['local_tag']} {image['image_hash']}")
    print("Dry run only; after fetching, start with:" if args.dry_run else "Images ready; start with:")
    print(shlex.join(vm + ["stack", "up", "-f", "<your prepared Spark stack.yaml>"]))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"Cannot fetch NICo images: {error}")
