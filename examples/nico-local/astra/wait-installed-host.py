#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Wait for a verified tenant disk boot without changing guest power state."""
import argparse
import json
from pathlib import Path
import subprocess
import time

PROBE = '''import json,pathlib,subprocess
def run(*args):return subprocess.run(args,capture_output=True,text=True,timeout=15)
root=run('findmnt','-J','-o','SOURCE,FSTYPE,LABEL','/')
cloud=run('cloud-init','status','--format=json')
print(json.dumps({'root':json.loads(root.stdout)['filesystems'][0],
 'cloud_init':json.loads(cloud.stdout),
 'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
 'kernel':run('uname','-r').stdout.strip(),
 'perftest':pathlib.Path('/opt/nico-test-perftest/run').is_file()}))
'''


def verify(snapshot, installer_log):
    if 'Images are identical.' not in installer_log:
        raise ValueError('installer has not reported successful image comparison')
    root = snapshot['root']
    if (root.get('source'), root.get('fstype'), root.get('label')) != ('/dev/vda1', 'ext4', 'cloudimg-rootfs'):
        raise ValueError('guest is not running the expected installed root filesystem')
    cloud = snapshot['cloud_init']
    if cloud.get('status') != 'done' or cloud.get('errors'):
        raise ValueError('installed guest cloud-init has not completed successfully')
    if not snapshot.get('boot_id') or not snapshot.get('perftest'):
        raise ValueError('installed guest identity or payload missing')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', type=int, choices=(1, 2))
    parser.add_argument('--installer-log', type=Path, required=True)
    parser.add_argument('--timeout', type=int, default=1800)
    options = parser.parse_args()
    if options.timeout < 1:
        parser.error('--timeout must be positive')
    deadline = time.monotonic() + options.timeout
    reason = 'no successful guest probe'
    while time.monotonic() < deadline:
        try:
            log = options.installer_log.read_text(errors='replace')
            result = subprocess.run(['vm', 'shell', f'nico-local-dpf-host-{options.host}', '--',
                'sudo', '-n', 'python3', '-c', PROBE], capture_output=True, text=True,
                timeout=max(0.1, min(30, deadline - time.monotonic())))
            if result.returncode:
                raise ValueError('guest management probe unavailable')
            snapshot = json.loads(result.stdout)
            verify(snapshot, log)
            print(json.dumps({'host': options.host, 'installed_boot_verified': True, **snapshot}))
            return
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
            reason = str(error) if isinstance(error, (ValueError, KeyError)) else type(error).__name__
        time.sleep(max(0, min(5, deadline - time.monotonic())))
    raise SystemExit('installed-host readiness timed out: ' + reason)


if __name__ == '__main__':
    main()
