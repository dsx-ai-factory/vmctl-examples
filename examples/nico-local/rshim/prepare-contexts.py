#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Stage self-contained stock-BFB variants of the pinned lab/BMC recipes."""
import json
import importlib.util
from pathlib import Path
import re
import shutil
import sys


def replace_once(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f'pinned recipe changed: expected one occurrence of {before!r}')
    return text.replace(before, after)


def refresh(source, destination, overrides):
    ignored = {'output', 'inputs', '.work', '__pycache__'}
    sources = {p.relative_to(source).as_posix(): p for p in source.rglob('*')
               if p.is_file() and not (set(p.relative_to(source).parts) & ignored)}
    previous = destination / '.stock-context.json'
    old = json.loads(previous.read_text()) if previous.exists() else []
    destination.mkdir(parents=True, exist_ok=True)
    for name, path in sources.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    for name, data in overrides.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, Path):
            shutil.copy2(data, target)
        else:
            target.write_text(data)
    current = sorted(sources.keys() | overrides.keys())
    for name in set(old) - set(current):
        (destination / name).unlink(missing_ok=True)
    previous.write_text(json.dumps(current) + '\n')


def prepare(repo, lab):
    example = repo / 'examples/nico-local'
    profile = example / 'rshim'
    pin = repo / 'examples/rshim/stock-bfb.json'
    # The stock BFB disables physical firmware flashing on the virtual board.
    # Model its declared UEFI/BSP contract in this profile's BMC image only;
    # the repository-built DPU image retains its original firmware defaults.
    versions = json.loads(pin.read_text())['versions']
    for component in ('uefi', 'bsp'):
        version = versions.get(component)
        if not isinstance(version, str) or not re.fullmatch(r'[A-Za-z0-9_./,:=@-]+', version):
            raise ValueError(f'stock BFB {component} version must be a non-empty firmware version')
    lab_recipe = (lab / 'Image.pkr.hcl').read_text()
    lab_recipe = replace_once(lab_recipe, '  sources = ["source.qemu.nico_lab"]', '''  sources = ["source.qemu.nico_lab"]
  provisioner "file" {
    source = "rshim/stock-bfb.json"
    destination = "/tmp/stock-bfb.json"
  }
  provisioner "shell" {
    inline = ["sudo install -D -m 0644 /tmp/stock-bfb.json /usr/share/nico-local/rshim/stock-bfb.json"]
  }''')
    lab_recipe = replace_once(lab_recipe, '    script          = "provision.sh"', '''    inline = ["sudo python3 /tmp/rshim-access/authorize-flavor.py /tmp/nico-local-native-doca-spec.json /tmp/vm-public-key /tmp/rshim-access/vsock-ssh.py", "sudo env BUILDX_GIT_INFO=false BUILDX_GIT_LABELS=false BUILDX_GIT_CHECK_DIRTY=false GOFLAGS=-buildvcs=false bash /tmp/rshim-provision.sh"]''')
    # Stage all inputs before the main provisioning shell runs.
    anchor = '  provisioner "shell" {\n    execute_command = '
    position = lab_recipe.index(anchor)
    lab_recipe = lab_recipe[:position] + '''  provisioner "file" {
    content = var.vm_ssh_authorized_key
    destination = "/tmp/vm-public-key"
  }
  provisioner "file" {
    source = "rshim-access"
    destination = "/tmp/rshim-access"
  }
  provisioner "file" {
    source = "provision.sh"
    destination = "/tmp/rshim-provision.sh"
  }
''' + lab_recipe[position:]
    refresh(lab, example / 'output/control-plane-rshim/build', {
        'Image.pkr.hcl': lab_recipe,
        'rshim/stock-bfb.json': pin,
        'publish-dpu-image.sh': profile / 'publish-stock-bfb.py',
        'rshim-access/authorize-flavor.py': profile / 'authorize-flavor.py',
        'rshim-access/vsock-ssh.py': profile / 'vsock-ssh.py',
    })
    bmc = example / 'bmc/build'
    bmc_recipe = (bmc / 'Image.pkr.hcl').read_text()
    for component in ('uefi', 'bsp'):
        pattern = (r'(variable "nico_dpu_' + component + r'_firmware" \{\s*'
                   r'type\s*=\s*string\s*default\s*=\s*)"[^"\n]+"')
        bmc_recipe, count = re.subn(pattern, lambda match: match[1] + json.dumps(versions[component]), bmc_recipe)
        if count != 1:
            raise ValueError(f'pinned BMC recipe changed: missing {component} firmware default')
    bmc_recipe = replace_once(bmc_recipe, '  sources = ["source.qemu.bmc"]', '''  sources = ["source.qemu.bmc"]
  provisioner "file" {
    source = "rshim"
    destination = "/tmp/rshim-install"
  }
  provisioner "shell" {
    inline = ["sudo bash /tmp/rshim-install/install-bmc-rshim.sh"]
  }''')
    for source in ('installer', 'build-installer-template.sh'):
        pattern = r'  provisioner "file" \{[^}]*source\s*=\s*"' + re.escape(source) + r'"[^}]*\}\n'
        bmc_recipe, count = re.subn(pattern, '', bmc_recipe)
        if count != 1:
            raise ValueError(f'pinned BMC recipe changed: missing {source} provisioner')
    bmc_recipe = '\n'.join(line for line in bmc_recipe.splitlines()
                           if 'sudo rm ' in line or not any(s in line for s in ('dpu-installer-template.img', 'nico-local-firmware-installer'))) + '\n'
    build_tools = (bmc / 'build-go-tools.sh').read_text()
    build_tools = '\n'.join(line for line in build_tools.splitlines()
                            if 'firmware-installer' not in line and 'installer-media' not in line) + '\n'
    inputs = json.loads((bmc / 'build-inputs.json').read_text())
    inputs['nico_local_go_source']['packages'] = ['examples/nico-local/src/bmc-proxy']
    refresh(bmc, example / 'output/bmc-rshim/build', {
        'Image.pkr.hcl': bmc_recipe,
        'build-go-tools.sh': build_tools,
        'build-inputs.json': json.dumps(inputs, indent=2) + '\n',
        'rshim/install-bmc-rshim.sh': profile / 'install-bmc-rshim.sh',
        'rshim/stock-bfb.json': pin,
    })
    spec = importlib.util.spec_from_file_location('stage_daemon', repo / 'examples/rshim/stage-daemon.py')
    daemon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(daemon)
    daemon.stage(repo / 'devices/rshim/guest', example / 'output/bmc-rshim/build/rshim/guest')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2:
            raise ValueError('usage: prepare-contexts.py LIBRARY_LAB_BUILD_DIRECTORY')
        prepare(Path(__file__).resolve().parents[3], Path(sys.argv[1]).resolve())
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f'Cannot stage stock-BFB recipes: {error}')
