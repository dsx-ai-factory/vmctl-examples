#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Adapt NVUE log rotation once per running stock HBN container."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

IMAGE = 'nvcr.io/nvidia/doca/doca_hbn:3.4.0-doca3.4.0'
OLD = 'killall -q -HUP rsyslogd'
# Run under rsyslog's existing AppArmor profile using cat and shell builtins.
RELOAD = '''pid=$(cat /run/rsyslogd.pid) || exit 1
                case "$pid" in ''|*[!0-9]*|0*|1) exit 1 ;; esac
                read -r name < "/proc/$pid/comm" || exit 1
                [ "$name" = rsyslogd ] || exit 1
                kill -HUP "$pid"'''


def patch(path):
    original = path.read_text()
    commands = [line.strip() for line in original.splitlines()]
    if OLD not in original and (original.count(RELOAD) == 3 or 'killall' not in original):
        return
    if commands.count(OLD) != 3 or original.count(OLD) != 3:
        raise ValueError('Unexpected HBN NVUE postrotate commands')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp) / path.name
        candidate.write_text(original.replace(OLD, RELOAD))
        shutil.copymode(path, candidate)
        subprocess.run(['logrotate', '-d', '-s', '/dev/null', str(candidate)], check=True,
                       stdout=subprocess.DEVNULL)
        os.replace(candidate, path)


def reconcile(state):
    result = subprocess.check_output(['crictl', 'ps', '--name', '^doca-hbn$', '-o', 'json'])
    for container in json.loads(result)['containers']:
        if (container['labels'].get('io.kubernetes.pod.namespace') != 'dpf-operator-system'
                or container['image'].get('userSpecifiedImage') != IMAGE):
            continue
        if not re.fullmatch('[0-9a-f]{64}', container['id']):
            raise ValueError('Unexpected container ID')
        marker = state / container['id']
        if marker.exists():
            continue
        subprocess.run(['crictl', 'exec', container['id'], 'python3', '-c',
                        Path(__file__).read_text(), 'inside'], check=True)
        marker.touch()


if __name__ == '__main__':
    if sys.argv[1:] == ['inside']:
        if not shutil.which('killall'):
            patch(Path('/etc/logrotate.d/nvued'))
    else:
        reconcile(Path('/run/nico-local-hbn-logrotate'))
