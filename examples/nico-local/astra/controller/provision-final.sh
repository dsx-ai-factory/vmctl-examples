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
