#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Stage the pinned controller layers without changing library or vendor source."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import urllib.request

HERE = Path(__file__).resolve().parent
NAMESPACE = 'nvcr.io/0494871591892252/devtech-core'


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'Expected exactly one recipe anchor: {old!r}')
    return text.replace(old, new)


def copy_recipe(source, destination):
    shutil.copytree(source, destination, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('inputs', 'output', '.work', '__pycache__'))
    return destination / 'Image.pkr.hcl'


def stage(workspace, output, chart=None):
    pin = json.loads((HERE / 'source.json').read_text())
    output.mkdir(parents=True, exist_ok=True)
    if chart is None:
        chart = output / 'dpf-operator.tgz'
        if not chart.exists():
            temporary = chart.with_suffix('.download')
            try:
                urllib.request.urlretrieve(pin['dpf_chart_url'], temporary)
                if hashlib.sha256(temporary.read_bytes()).hexdigest() != pin['dpf_chart_sha256']:
                    raise ValueError('Official DPF chart checksum mismatch')
                temporary.replace(chart)
            finally:
                temporary.unlink(missing_ok=True)
    if hashlib.sha256(chart.read_bytes()).hexdigest() != pin['dpf_chart_sha256']:
        raise ValueError('Official DPF chart checksum mismatch')
    library = workspace / 'library/nico'
    # The ASTRA build runs natively on its ARM64 KVM host. The generic
    # dependency recipe's cortex-a72 default cannot run on Spark4 with KVM.
    dependencies = output / 'deps/build'
    recipe = copy_recipe(library / 'deps-arm64/build', dependencies)
    recipe.write_text(replace_once(recipe.read_text(),
                                  'cpu_model            = var.vm_cpu_model',
                                  'cpu_model            = "host"'))
    images = output / 'images/build'
    recipe = copy_recipe(library / 'images-arm64/build', images)
    text = recipe.read_text()
    text = replace_once(text, '"https://github.com/NVIDIA/infra-controller.git"',
                        json.dumps(pin['nico_repository']))
    text = replace_once(text, '"5bd234db9575ebb88bcc0b12a37c1c7c1e072575"',
                        json.dumps(pin['nico_revision']))
    text = replace_once(text, 'cpu_model            = var.vm_cpu_model',
                        'cpu_model            = "host"')
    # Core compilation shares this guest with MicroK8s and its registry.
    # Leave headroom for those services while limiting compiler parallelism.
    text = replace_once(text, 'memory               = 24576',
                        'memory               = 65536')
    text = replace_once(text, 'cpus                 = 8',
                        'cpus                 = 4')
    recipe.write_text(text)

    control = output / 'control-plane/build'
    recipe = copy_recipe(library / 'control-plane-dpf-arm64/build', control)
    text = replace_once(recipe.read_text(), '"library/nico-images-arm64:latest"',
                        json.dumps(f'{NAMESPACE}/nico-astra-images:local'))
    text = replace_once(text, 'cpu_model            = var.vm_cpu_model',
                        'cpu_model            = "host"')
    text = replace_once(text, '  sources = ["source.qemu.nico_control_plane"]', '''  sources = ["source.qemu.nico_control_plane"]
  provisioner "file" {
    source = "astra-inputs"
    destination = "/tmp/astra-inputs"
  }''')
    recipe.write_text(text)
    inputs = control / 'astra-inputs'
    inputs.mkdir(exist_ok=True)
    shutil.copy2(chart, inputs / 'dpf-operator.tgz')
    shutil.copy2(HERE / 'source.json', inputs / 'source.json')
    shutil.copy2(HERE / 'dpfoperatorconfig.yaml.tmpl', inputs / 'dpfoperatorconfig.yaml.tmpl')
    shutil.copy2(control / 'provision.sh', control / 'provision-library.sh')
    # The library script is an explicit build input; the wrapper selects public
    # release artifacts through upstream's supported deployment variables.
    shutil.copy2(control / 'provision-library.sh', inputs / 'provision-library.sh')
    shutil.copy2(HERE / 'provision-control-plane.sh', control / 'provision.sh')
    host = output / 'host-os/build'
    example = workspace / 'examples/nico-local'
    recipe = copy_recipe(example / 'host-os/build', host)
    text = replace_once(recipe.read_text(),
                        'curl frr netcat-openbsd iproute2 ethtool',
                        'curl frr netcat-openbsd iproute2 ethtool perftest rdma-core ibverbs-utils')
    text = replace_once(text, '      "sudo rm -rf /var/lib/apt/lists/*",',
                        '      "sudo install -d -m 0755 /opt/nico-test-perftest",\n'
                        '      "sudo ln -s /usr/bin/ib_write_bw /opt/nico-test-perftest/run",\n'
                        '      "sudo rm -rf /var/lib/apt/lists/*",')
    recipe.write_text(text)
    runpy.run_path(str(example / 'stage-build-inputs.py'))['stage'](host, {
        'PKR_VAR_nico_local_nvidia_gpu': str(workspace / 'devices/nvidia_gpu')})
    return images, control, host


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=HERE.parents[3])
    parser.add_argument('--output', type=Path, default=HERE.parent / 'output/controller')
    parser.add_argument('--chart', type=Path)
    args = parser.parse_args()
    for directory in stage(args.workspace.resolve(), args.output.resolve(), args.chart):
        print(directory)
