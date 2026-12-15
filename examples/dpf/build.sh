#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
set -euo pipefail
example=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(cd -- "$example/../.." && pwd)
"$example/scripts/check-host.sh"
cd "$repo"
bash devices/rshim/bootmedia/loader/build.sh
bash devices/mlx5/cmd/mlx5-device-uefi/build-rom.sh
vm devices build "$repo/devices/rshim"
vm devices build "$repo/devices/mlx5/cmd/mlx5-direct"
root_context="$example/output/build-root"
python3 "$repo/examples/rshim/prepare-root.py" \
    "$repo/library/roots/ubuntu-26.04-arm64" "$root_context"
vm image build --arg qemu_accelerator=kvm --arg qemu_cpu_model=host -t library/ubuntu-26.04-arm64:latest "$root_context"
for role in management control-plane; do
    context="$example/output/build-$role"
    mkdir -p "$context/inputs"
    cp "$example/images/node/Image.pkr.hcl" "$context/"
    cp "$example/images/node/install.sh" "$context/"
    cp "$example/versions.env" "$context/inputs/versions.env"
    python3 - "$context" "$role" <<'PY'
import pathlib, sys
context = pathlib.Path(sys.argv[1])
if sys.argv[2] == 'control-plane':
    # This is the API version required by the unchanged DPF 26.4 test profile.
    path = context / 'inputs/versions.env'
    path.write_text('\n'.join('KUBERNETES_VERSION=v1.34.0'
                            if line.startswith('KUBERNETES_VERSION=') else line
                            for line in path.read_text().splitlines()) + '\n')
path = context / 'install.sh'
path.write_text(path.read_text().replace('cloud-init clean --logs', '''
# RShim exposes /dev/rshimN through CUSE and negotiates DMA through VFIO.
# Its upstream DMS init container mounts /dev but not /lib/modules, so the
# node owns loading these modules before containers start.
if ! modprobe cuse; then
  apt-get install -y --no-install-recommends "linux-modules-extra-$(uname -r)"
  modprobe cuse
fi
modprobe vfio-pci
printf '%s\\n' cuse vfio-pci >/etc/modules-load.d/rshim.conf
cloud-init clean --logs'''))
PY
    case "$role" in
        management) image=dpf/stock-node:latest ;;
        control-plane) image=dpf/stock-control-plane:latest ;;
    esac
    vm image build -t "$image" --arg "dpf_role=$role" "$context"
done
vm image build -t dpf/stock-target:latest "$example/images/target"
