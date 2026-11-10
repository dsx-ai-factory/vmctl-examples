#!/bin/bash
# Install stock userspace for the isolated ARM64 CX9/Weave probe.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
[[ $(uname -m) == aarch64 ]]
python3 - <<'PY'
import urllib.request
from pathlib import Path
base = 'https://linux.mellanox.com/public/repo/doca/3.5.0/ubuntu24.04/arm64-dpu'
data = urllib.request.urlopen(base + '/nvidia-doca-debian-gpg-public-key.asc', timeout=30).read()
key = Path('/usr/share/keyrings/svpc-doca.' + ('asc' if data.startswith(b'-----BEGIN') else 'gpg'))
key.write_bytes(data)
Path('/etc/apt/sources.list.d/svpc-doca.sources').write_text(
    f'Types: deb\nURIs: {base}\nSuites: /\nSigned-By: {key}\n')
PY
apt-get update -qq
apt-get install -y "linux-modules-extra-$(uname -r)" docker.io jq rdma-core \
  ibverbs-utils perftest doca-openvswitch-switch=3.5.0052-1 doca-openvswitch-common=3.5.0052-1
modprobe mlx5_ib
for pci in 0000:01:00.0 0000:02:00.0; do
  devlink dev param set "pci/$pci" name flow_steering_mode value dmfs cmode runtime
  devlink dev eswitch set "pci/$pci" mode switchdev
done
udevadm settle
systemctl enable --now openvswitch-switch
ovs-vsctl set Open_vSwitch . other_config:doca-init=false other_config:dpdk-init=false other_config:hw-offload=false
systemctl restart openvswitch-switch
ovs-vsctl get Open_vSwitch . other_config
docker pull nvcr.io/nvidia/doca/weave-system@sha256:1fbe5511ad0d722f37ecc3ef87f987da0921775329e7ed7e48e0d30ac5d383a5
