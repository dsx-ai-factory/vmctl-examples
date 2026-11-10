#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Stage the example's complete, pinned BMC recipe before vm image cache lookup."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import urllib.request

HERE = Path(__file__).resolve().parent


def stage(workspace, output, archive):
    source = workspace / 'library/bmc'
    if not (source / 'stage-source.py').is_file():
        raise ValueError('Run in the composed source workspace, or pass --workspace to it')
    pin = json.loads((HERE / 'source.json').read_text())
    if archive is None:
        archive = output / 'source.tar.gz'
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.exists():
            temporary = archive.with_suffix('.download')
            try:
                urllib.request.urlretrieve(pin['archive_url'], temporary)
                if hashlib.sha256(temporary.read_bytes()).hexdigest() != pin['archive_sha256']:
                    raise ValueError('BMC source archive checksum mismatch')
                temporary.replace(archive)
            finally:
                temporary.unlink(missing_ok=True)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != pin['archive_sha256']:
        raise ValueError('BMC source archive checksum mismatch')
    recipe = output / 'base/build'
    recipe.mkdir(parents=True, exist_ok=True)
    text = (source / 'arm64/build/Image.pkr.hcl').read_text()
    text = text.replace('vm_name = "library/bmc-arm64"', 'vm_name = "nico-astra-bmc-base"')
    (recipe / 'Image.pkr.hcl').write_text(text)
    runpy.run_path(str(source / 'stage-source.py'))['stage'](recipe)
    inputs = recipe / 'inputs'
    shutil.rmtree(inputs / 'adapter')
    mock = inputs / 'bmc-mock'
    shutil.rmtree(mock)
    mock.mkdir()
    for name in ('build.sh', 'Containerfile', 'astra-bmc.patch'):
        shutil.copy2(HERE / name, mock / name)
    shutil.copy2(archive, mock / 'source.tar.gz')
    (mock / 'source.env').write_text(
        f"BMC_MOCK_UPSTREAM_COMMIT={pin['commit']}\n"
        f"BMC_MOCK_UPSTREAM_ARCHIVE_SHA256={pin['archive_sha256']}\n")
    (mock / 'image-reference.sh').write_text(
        '#!/bin/sh\nset -eu\nprintf "%s\\n" '
        'nvcr.io/0494871591892252/devtech-core/nico-astra-bmc-mock:local\n')
    shutil.copy2(HERE / 'run-bmc-mock.sh', inputs / 'run-bmc-mock.sh')
    # Copy the existing example child recipe; only its explicit parent changes.
    child_source = workspace / 'examples/nico-local/bmc/build'
    child = output / 'bmc/build'
    if child.exists():
        shutil.rmtree(child)
    shutil.copytree(child_source, child,
                    ignore=shutil.ignore_patterns('output', 'inputs', '__pycache__', '.work'))
    p = child / 'Image.pkr.hcl'
    text = p.read_text().replace(
        'local.bmc_is_aarch64 ? "library/bmc-arm64:latest" : "library/bmc-amd64:latest"',
        '"nvcr.io/0494871591892252/devtech-core/nico-astra-bmc-base:local"')
    p.write_text(text)
    runpy.run_path(str(workspace / 'examples/nico-local/stage-build-inputs.py'))['stage'](child, {})
    return recipe, child


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=HERE.parents[3])
    parser.add_argument('--output', type=Path, default=HERE.parent / 'output')
    parser.add_argument('--archive', type=Path)
    args = parser.parse_args()
    for recipe in stage(args.workspace.resolve(), args.output.resolve(),
                        args.archive.resolve() if args.archive else None):
        print(recipe)
