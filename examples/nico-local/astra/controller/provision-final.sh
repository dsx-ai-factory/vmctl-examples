#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
cloud-init status --wait
/snap/bin/microk8s status --wait-ready
install -d -m 0755 /usr/share/nico-astra
cp -a /tmp/astra-build/media /usr/share/nico-astra/
for file in configure.py site.toml pre-ovs.sh RA2.2-runtime.yaml source.json media.json configure-astra-site.sh; do
  install -m 0644 "/tmp/astra-build/$file" "/usr/share/nico-astra/$file"
done
python3 - <<'PY'
import hashlib,json
from pathlib import Path
root=Path('/usr/share/nico-astra')
(root/'media').chmod(0o755)
for name,expected in json.loads((root/'media.json').read_text()).items():
    with (root/'media'/name).open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=expected:
            raise SystemExit('BF4 media checksum mismatch: '+name)
    (root/'media'/name).chmod(0o644)
PY
# Build the simulation installer inside the image recipe, after cache lookup.
if ! command -v xorriso >/dev/null; then
  # This is an ARM64 image. Use Ubuntu's official ports archive, including
  # security pockets, rather than the inherited x86 archive hostnames.
  python3 - <<'PYAPT'
from pathlib import Path
for path in list(Path('/etc/apt').glob('sources.list')) + list(Path('/etc/apt/sources.list.d').glob('*')):
    if path.suffix not in ('.list', '.sources') or not path.is_file():
        continue
    text = path.read_text()
    for host in ('archive.ubuntu.com/ubuntu', 'security.ubuntu.com/ubuntu'):
        for scheme in ('http://', 'https://'):
            text = text.replace(scheme + host, 'https://ports.ubuntu.com/ubuntu-ports')
    path.write_text(text)
PYAPT
  apt-get update -o Acquire::Languages=none -o Acquire::Retries=1 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30
  apt-get install -y --no-install-recommends xorriso
fi
python3 /tmp/astra-build/installer/build-installer.py \
  --media /usr/share/nico-astra/media --manifest /usr/share/nico-astra/media.json
python3 - <<'PYCONFIG'
from pathlib import Path
site = Path('/usr/share/nico-astra/site.toml')
vendor = 'bf4-os-doca-bundle-3.3.0-1000_26.01_ubuntu-24.04_64k.iso'
text = site.read_text()
if text.count(vendor) != 1:
    raise ValueError('Expected exactly one BF4 vendor ISO reference in site configuration')
import json
manifest = json.loads(Path('/usr/share/nico-astra/media.json').read_text())
names = [name for name in manifest if name.startswith(vendor.removesuffix('.iso') + '-vmctl-') and name.endswith('.iso')]
if len(names) != 1:
    raise ValueError('Expected exactly one derived BF4 ISO in media manifest')
site.write_text(text.replace(vendor, names[0]))
PYCONFIG
install -m 0644 /tmp/astra-build/nico-astra-media.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now nico-astra-media.service
bash /tmp/astra-build/install-kamaji.sh
python3 /usr/share/nico-astra/configure.py
/usr/local/libexec/vm-nico-prepare-certificate-refresh
rm -rf /tmp/astra-build
cloud-init clean --logs
rm -f /var/lib/dbus/machine-id
truncate -s 0 /etc/machine-id
