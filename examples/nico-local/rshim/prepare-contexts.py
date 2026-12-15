#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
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


def prepare_nico_images(repo, source):
    profile = repo / 'examples/nico-local/rshim'
    recipe = replace_once((source / 'Image.pkr.hcl').read_text(),
        '  sources = ["source.qemu.nico_images"]', '''  sources = ["source.qemu.nico_images"]
  provisioner "file" {
    source = "limit-site-agent.py"
    destination = "/tmp/nico-limit-site-agent.py"
  }''')
    provision = replace_once((source / 'provision.sh').read_text(),
        'grep -Fq \'https://packages.fluentbit.io/\' "$fluent_bit_list"\n',
        'grep -Fq \'https://packages.fluentbit.io/\' "$fluent_bit_list"\n'
        'python3 /tmp/nico-limit-site-agent.py "$source_dir"\n')
    destination = repo / 'examples/nico-local/output/nico-images-rshim/build'
    refresh(source, destination, {'Image.pkr.hcl': recipe, 'provision.sh': provision,
                                  'limit-site-agent.py': profile / 'limit-site-agent.py'})
    return destination


def omit_block(text, start, end):
    """Remove one pinned recipe block, keeping the following command."""
    if text.count(start) != 1:
        raise ValueError(f'pinned recipe changed at {start!r}')
    before, rest = text.split(start)
    if end not in rest:
        raise ValueError(f'pinned recipe changed before {end!r}')
    return before + rest[rest.index(end):]


def prepare(repo, lab):
    example = repo / 'examples/nico-local'
    profile = example / 'rshim'
    pin = repo / 'examples/rshim/stock-bfb.json'
    # The stock BFB disables physical firmware flashing on the virtual board.
    # Model its declared UEFI/BSP contract in the BMC image.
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
  provisioner "file" {
    source = "rshim/configure-bmc-time.py"
    destination = "/tmp/configure-bmc-time.py"
  }
  provisioner "shell" {
    inline = ["sudo install -D -m 0644 /tmp/stock-bfb.json /usr/share/nico-local/rshim/stock-bfb.json", "sudo install -D -m 0755 /tmp/configure-bmc-time.py /usr/share/nico-local/rshim/configure-bmc-time.py"]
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
    finalize = replace_once((lab / 'finalize.sh').read_text(),
        '/snap/bin/microk8s status --wait-ready\n', '''/snap/bin/microk8s status --wait-ready
# A one-second pg_isready timeout can restart PostgreSQL under image-build load,
# interrupting Temporal and the site-agent rollout. Retain both probes with a
# longer execution budget instead of disabling health checks.
# The standalone database serving Temporal was throttled in 88% of quota
# periods at 500m CPU during registration. Give it room to execute while
# retaining a finite limit appropriate for the single-node lab.
/snap/bin/microk8s kubectl patch statefulset postgres -n postgres --type=strategic \\
  -p '{"spec":{"template":{"spec":{"containers":[{"name":"postgres","resources":{"requests":{"cpu":"1","memory":"512Mi"},"limits":{"cpu":"2","memory":"1Gi"}},"livenessProbe":{"timeoutSeconds":5},"readinessProbe":{"timeoutSeconds":5}}]}}}}' >/dev/null
/snap/bin/microk8s kubectl rollout status statefulset/postgres -n postgres --timeout=300s
''')
    # Stock-BFB image finalization restarts three site agents serially. The
    # five-minute default expired with two already updated on the Spark build.
    # Keep the readiness gate and allow the remaining replica time to finish.
    site_agent = replace_once((lab / 'start-site-agent.sh').read_text(),
                              'rollout status statefulset/nico-rest-site-agent -n nico-rest --timeout=300s',
                              'rollout status statefulset/nico-rest-site-agent -n nico-rest --timeout=900s')
    host_os = replace_once((lab / 'configure-host-os.sh').read_text(),
        '  arguments=(--config - --fail-with-body --silent --show-error --max-time 30 --request "$method")\n',
        '''  request_timeout=30
  if [[ "$method" = POST && "$path" = /operating-system ]]; then request_timeout=120; fi
  arguments=(--config - --fail-with-body --silent --show-error --max-time "$request_timeout" --request "$method")
''')
    dpf_endpoints = replace_once((lab / 'configure-dpf-endpoints.sh').read_text(),
        'bfb_registry_address="https://192.168.50.250:$bfb_registry_node_port"',
        'bfb_registry_address="http://192.168.50.250:$bfb_registry_node_port"')
    # The stock BMC streams a large BFB through emulated USB before the guest
    # can install it. Allow time for both transfer and installation.
    dpf_endpoints = replace_once(dpf_endpoints,
        'provisioningController:{registry:{loadBalancerAddress:$address}}',
        'provisioningController:{registry:{loadBalancerAddress:$address},osInstallTimeout:"3h"}')
    dpf_registry = (lab / 'k8s/dpf-bfb-registry-service.yaml').read_text()
    dpf_registry = replace_once(dpf_registry, '    - name: https\n      port: 8443\n      targetPort: 8443\n',
                                '    - name: http\n      port: 8082\n      targetPort: 8082\n')
    attach = replace_once((lab / 'attach-nico.sh').read_text(),
        '  -f "$example_dir/k8s/networks.yaml"\n',
        '  -f "$example_dir/k8s/networks.yaml"\n'
        'KUBECTL_BIN=$KUBECTL_BIN KUBECONFIG=$KUBECONFIG \\\n  python3 "$example_dir/rshim/configure-bmc-time.py"\n')
    pxe_builder = replace_once((lab / 'build-pxe-artifacts.sh').read_text(),
        'if [[ "$builder_ready" == false ]]; then\n', '''builder_ready=false
if docker image inspect "$builder_image" >/dev/null 2>&1; then
  builder_ready=true
fi
if [[ "$builder_ready" == false ]]; then
''')
    pxe_builder = replace_once(pxe_builder, 'trap cleanup EXIT HUP INT TERM\n', '''trap cleanup EXIT HUP INT TERM
# Build in a writable temporary copy of the pinned NICo iPXE tree. The
# original source, including its separately licensed inputs, stays external.
[[ -d "$vendor_source/pxe/ipxe/local" && -d "$vendor_source/pxe/ipxe/upstream/src" ]] || {
  echo 'pinned NICo iPXE sources are incomplete' >&2
  exit 1
}
for input in branding.h general.h settings.h embed.ipxe \\
  0001-fix-update-to-allow-iPXE-to-boot-on-BlueField-NICs.patch; do
  [[ -s "$vendor_source/pxe/ipxe/local/$input" ]] || {
    echo "missing pinned NICo iPXE input: $input" >&2
    exit 1
  }
done
cp -a "$vendor_source/pxe/ipxe" "$work_dir/ipxe"
''')
    # The shared PXE recipe also builds a custom DPU imager. Only the
    # host imager and Scout are consumed when RShim installs the stock BFB.
    pxe_builder = omit_block(pxe_builder, '  "$work_dir/qcow-dpu-extra/opt/forge"',
                             '  "$work_dir/scout-output"')
    pxe_builder = omit_block(pxe_builder, 'install -m 0755 "$asset_root/disk-imaging.sh"',
                             'if [[ "$build_host_installer" == true ]]; then')
    pxe_builder = omit_block(pxe_builder, '    if [ -x /work/qcow-dpu-extra/',
                             '    if [ -x /work/qcow-host-extra/')
    pxe_builder = omit_block(pxe_builder, 'if [[ "$build_host_installer" == true ]]; then\n  install -m 0644',
                             'install -m 0644 "$work_dir/ipxe/')
    pxe_builder = replace_once(pxe_builder, 'install -m 0644 "$work_dir/ipxe/',
                               'install -m 0644 "$work_dir/host-qcow-output/qcow-imager.efi" '
                               '"$context_dir/aarch64/qcow-imager.efi"\ninstall -m 0644 "$work_dir/ipxe/')
    pxe_builder = omit_block(pxe_builder, '  "$asset_root/disk-imaging.sh"', '  "$asset_root/host-disk-imaging.sh"')
    lab_recipe = omit_block(lab_recipe, '  provisioner "file" {\n    source      = "boot-artifacts/disk-imaging.sh"',
                            '  provisioner "file" {\n    source      = "boot-artifacts/host-disk-imaging.sh"')
    tools = replace_once((lab / 'build-go-tools.sh').read_text(),
                         'registry-proxy installer-media;', 'registry-proxy;')
    tools = omit_block(tools, 'build arm64 /tmp/nico-local-firmware-installer ',
                       'build "$arch" /usr/share/nico-local/boot-artifacts/nico-local-tftpd')
    provision = omit_block((lab / 'provision.sh').read_text(), 'test -s /tmp/nico-local-firmware-installer',
                           'test -s /tmp/nico-local-host-firmware-installer')
    provision = omit_block(provision, 'install -m 0755 /tmp/nico-local-pxe-disk-imaging',
                           'install -m 0755 /tmp/nico-local-pxe-host-disk-imaging')
    inputs = json.loads((lab / 'build-inputs.json').read_text())
    packages = inputs['nico_local_go_source']['packages']
    packages.remove('library/dpu/build/cmd/firmware-installer')
    packages.remove('examples/nico-local/src/installer-media')
    refresh(lab, example / 'output/control-plane-rshim/build', {
        'build-go-tools.sh': tools,
        'build-inputs.json': json.dumps(inputs, indent=2) + '\n',
        'provision.sh': provision,
        'Image.pkr.hcl': lab_recipe,
        'finalize.sh': finalize,
        'start-site-agent.sh': site_agent,
        'configure-host-os.sh': host_os,
        'configure-dpf-endpoints.sh': dpf_endpoints,
        'attach-nico.sh': attach,
        'rshim/configure-bmc-time.py': profile / 'configure-bmc-time.py',
        'k8s/dpf-bfb-registry-service.yaml': dpf_registry,
        'build-pxe-artifacts.sh': pxe_builder,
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
    refresh(bmc, example / 'output/bmc-rshim/build', {
        'Image.pkr.hcl': bmc_recipe,
        'rshim/install-bmc-rshim.sh': profile / 'install-bmc-rshim.sh',
        'rshim/stock-bfb.json': pin,
    })
    spec = importlib.util.spec_from_file_location('stage_daemon', repo / 'examples/rshim/stage-daemon.py')
    daemon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(daemon)
    daemon.stage(repo / 'devices/rshim/guest', example / 'output/bmc-rshim/build/rshim/guest')


if __name__ == '__main__':
    try:
        if len(sys.argv) not in (2, 3):
            raise ValueError('usage: prepare-contexts.py LIBRARY_LAB_BUILD_DIRECTORY [NICO_IMAGES_BUILD_DIRECTORY]')
        repo = Path(__file__).resolve().parents[3]
        prepare(repo, Path(sys.argv[1]).resolve())
        if len(sys.argv) == 3:
            prepare_nico_images(repo, Path(sys.argv[2]).resolve())
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f'Cannot stage stock-BFB recipes: {error}')
