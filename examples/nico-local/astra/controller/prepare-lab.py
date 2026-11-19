#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Stage the lab, RMS, and ASTRA image layers and all their imported inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import urllib.request

HERE = Path(__file__).resolve().parent
helpers = runpy.run_path(str(HERE / 'stage.py'))
copy_recipe, replace_once = helpers['copy_recipe'], helpers['replace_once']
NAMESPACE = helpers['NAMESPACE']


def stage_scout(lab):
    shutil.copy2(HERE / 'scout-postinst.patch', lab / 'boot-artifacts/scout-postinst.patch')
    shutil.copy2(HERE / 'build-scout-supervisor.sh', lab / 'build-scout-supervisor.sh')
    recipe = lab / 'Image.pkr.hcl'
    recipe.write_text(replace_once(recipe.read_text(), '  sources = ["source.qemu.nico_lab"]', '''  sources = ["source.qemu.nico_lab"]
  provisioner "file" {
    source = "build-scout-supervisor.sh"
    destination = "/tmp/nico-astra-build-scout-supervisor"
  }'''))
    provision = lab / 'provision.sh'
    provision.write_text(replace_once(provision.read_text(),
        'install -m 0644 /tmp/nico-local-scout-postinst.patch',
        'install -m 0755 /tmp/nico-astra-build-scout-supervisor /usr/share/nico-local/boot-artifacts/build-scout-supervisor.sh\n'
        'install -m 0644 /tmp/nico-local-scout-postinst.patch'))
    pxe = lab / 'build-pxe-artifacts.sh'
    text = replace_once(pxe.read_text(), 'vendor_source=$source_root',
                        'vendor_source=$source_root\nbash "$asset_root/build-scout-supervisor.sh" /opt/nico')
    text = replace_once(text,
        'install -m 0755 /usr/share/nico/forge-scout "$scout_package/opt/forge/forge-scout"',
        'install -m 0755 /usr/share/nico/forge-scout "$scout_package/opt/forge/forge-scout"\n'
        'install -m 0755 /usr/share/nico/mlx-firmware-supervisor "$scout_package/opt/forge/mlx-firmware-supervisor"')
    pxe.write_text(text)


def prepare(workspace, output, media, host_image, dpu_image, cni):
    manifest = json.loads((HERE / 'media.json').read_text())
    for name, expected in manifest.items():
        with (media / name).open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != expected:
            raise ValueError(f'BF4 media checksum mismatch: {name}: {actual}')
    example = workspace / 'examples/nico-local'
    library = workspace / 'library/nico'
    stage_inputs = runpy.run_path(str(example / 'stage-build-inputs.py'))['stage']
    lab = output / 'lab/build'
    recipe = copy_recipe(library / 'lab-arm64/build', lab)
    recipe.write_text(replace_once(recipe.read_text(), '"library/nico-dpf-arm64:latest"',
                                  json.dumps(f'{NAMESPACE}/nico-astra-control-plane:local')))
    stage_scout(lab)
    # The BF3 install payload keeps the generic image's artifact contract. The
    # ASTRA deployment below selects the checksum-pinned BF4 ISO instead.
    import yaml
    spec = yaml.safe_load((example / 'flavors/doca-on-v1.yaml').read_text())['spec']
    flavor = output / 'native-bf3-spec.json'
    flavor.write_text(json.dumps(spec))
    stage_inputs(lab, {
        'PKR_VAR_nico_local_dpu_image': str(dpu_image),
        'PKR_VAR_nico_local_host_image': str(host_image),
        'PKR_VAR_nico_local_native_doca_spec': str(flavor),
        'PKR_VAR_nico_local_ovs_cni_artifacts': str(cni),
        'PKR_VAR_nico_local_nvidia_gpu': str(workspace / 'devices/nvidia_gpu'),
    })
    rms = output / 'rms/build'
    recipe = copy_recipe(library / 'rms-arm64/build', rms)
    recipe.write_text(replace_once(recipe.read_text(), 'cpu_model            = var.vm_cpu_model',
                                  'cpu_model            = "host"'))
    rack = output / 'rack.toml'
    rack.write_text(subprocess.check_output(['python3', str(example / 'nvlink-site-config.py'), '2'], text=True))
    stage_inputs(rms, {'PKR_VAR_nico_rms_site_config': str(rack)})
    final = prepare_final(output, media, manifest)
    return lab, rms, final


def prepare_final(output, media, manifest):
    """Stage the final custom lab layer independently of unchanged parents."""
    final = output / 'final/build'
    final.mkdir(parents=True, exist_ok=True)
    inputs = final / 'inputs'
    inputs.mkdir(exist_ok=True)
    for name in ('Image.pkr.hcl', 'provision-final.sh', 'configure.py', 'site.toml',
                 'pre-ovs.sh', 'nico-astra-media.service', 'source.json', 'media.json',
                 'RA2.2-runtime.yaml', 'configure-astra-site.sh', 'install-kamaji.sh'):
        destination = final if name in ('Image.pkr.hcl', 'provision-final.sh') else inputs
        shutil.copy2(HERE / name, destination / name)
    pin = json.loads((HERE / 'source.json').read_text())
    chart = inputs / f"kamaji-{pin['kamaji_version']}.tgz"
    if not chart.exists():
        subprocess.run(['helm', 'pull', pin['kamaji_chart'], '--version',
                        pin['kamaji_version'], '--destination', str(inputs)], check=True)
    values = inputs / 'kamaji-values.yaml'
    if not values.exists():
        values.write_bytes(urllib.request.urlopen(pin['kamaji_values_url']).read())
    for artifact, key in ((chart, 'kamaji_chart_sha256'), (values, 'kamaji_values_sha256')):
        if hashlib.sha256(artifact.read_bytes()).hexdigest() != pin[key]:
            raise ValueError(f'Kamaji artifact checksum mismatch: {artifact}')
    target = inputs / 'media'
    target.mkdir(exist_ok=True)
    for name in manifest:
        shutil.copyfile(media / name, target / name)
    stage_installer(final)
    return final


def stage_installer(final):
    inputs = final / 'inputs'
    shutil.copytree(HERE / 'installer/build', inputs / 'installer', dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__'))
    installer = inputs / 'installer'
    builder = runpy.run_path(str(installer / 'build-installer.py'))
    payloads = {'etc/bf.cfg': (installer / 'bf.cfg').read_bytes(),
                'opt/vmctl-astra/configure-installed.py': (installer / 'configure-installed.py').read_bytes(),
                'opt/vmctl-astra/vmctl-lab-hugepages.service': (installer / 'vmctl-lab-hugepages.service').read_bytes()}
    name = builder['derived_name'](payloads, (installer / 'build-installer.py').read_bytes())
    recipe = final / 'Image.pkr.hcl'
    text = recipe.read_text()
    if text.count('@@ASTRA_INSTALLER@@') != 4:
        raise ValueError('Expected four installer export placeholders')
    recipe.write_text(text.replace('@@ASTRA_INSTALLER@@', name))
    (final / 'output/installer-media').mkdir(parents=True, exist_ok=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace', type=Path, default=HERE.parents[3])
    p.add_argument('--output', type=Path, default=HERE.parent / 'output/controller')
    for arg in ('media', 'host-image', 'dpu-image', 'cni'):
        p.add_argument('--' + arg, type=Path, required=True)
    a = p.parse_args()
    for path in prepare(*[v.resolve() for v in
                         (a.workspace, a.output, a.media, a.host_image, a.dpu_image, a.cni)]):
        print(path)
