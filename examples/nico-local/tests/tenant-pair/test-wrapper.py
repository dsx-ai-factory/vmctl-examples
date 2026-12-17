# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import json
import os
from pathlib import Path
import shutil
import runpy
import subprocess
import tempfile
import unittest

import yaml

EXAMPLE = Path(__file__).resolve().parents[2]


class AllocationWrapper(unittest.TestCase):
    def test_stack_key_survives_retries_and_rotates_without_removing_other_keys(self):
        authorize = runpy.run_path(str(EXAMPLE / "configure-tenant-login.py"))["authorize"]
        data = "#cloud-config\nusers: [default, {name: vm, ssh_authorized_keys: [operator-key]}]\npackages: [curl]\n"
        first = authorize(data, "ssh-ed25519 first stack")
        self.assertEqual(authorize(first, "ssh-ed25519 first stack"), first)
        rotated = yaml.safe_load(authorize(first, "ssh-ed25519 second stack"))
        self.assertEqual(rotated["packages"], ["curl"])
        self.assertEqual(rotated["users"], ["default", {"name": "vm", "ssh_authorized_keys":
                         ["operator-key", "ssh-ed25519 second nico-local-dpf-stack"]}])
        fresh = yaml.safe_load(authorize("#cloud-config\n{}\n", "ssh-ed25519 first"))
        self.assertEqual(fresh["users"][1]["name"], "vm")

    def test_readiness_precedes_allocation_and_exports_two_host_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            example = root / 'examples/nico-local'
            example.mkdir(parents=True)
            for name in ('configure-tenant.sh', 'progress.sh'):
                shutil.copy2(EXAMPLE / name, example / name)
            # topology.sh names the rendered stack the service uplink reads and
            # the published port offset.
            (example / 'topology.sh').write_text(
                'stack_file=$example_dir/output/stack.yaml\nNICO_LOCAL_PORT_OFFSET=0\n')
            (example / 'host-platform.sh').write_text('nico_local_select_host_platform() { :; }\n')
            for name in ('configure-service-uplink.py', 'configure-service-bgp.py',
                         'verify-service-bgp.py', 'verify-admin-routes.py', 'configure-tenant-login.py'):
                (example / name).write_text(
                    'import os\nfrom pathlib import Path\n'
                    'with open(os.environ["CALL_LOG"], "a") as log: log.write(Path(__file__).name + "\\n")\n'
                    'if os.environ.get("FAIL_STAGE") == Path(__file__).name: raise SystemExit(9)\n')
            token = example / 'get-token.sh'
            token.write_text('#!/bin/sh\necho fixture-token\n')
            token.chmod(0o755)
            allocate = root / 'library/nico/lab/build/configure-vpc.sh'
            allocate.parent.mkdir(parents=True)
            allocate.write_text('#!/usr/bin/env python3\nimport os, json, sys, subprocess\n'
                'with open(os.environ["CALL_LOG"], "a") as log: log.write("allocate\\n")\n'
                'json.dump({"isolation": os.environ["NICO_LOCAL_VERIFY_UNALLOCATED_HOST"], '
                '"wait": os.environ["NICO_LOCAL_VPC_WAIT_SECONDS"], "token": sys.stdin.read(), "refreshed": subprocess.check_output([os.environ["NICO_REST_TOKEN_COMMAND"]], text=True), '
                '"nvlink": os.environ.get("NICO_LOCAL_NVLINK_LOGICAL_PARTITION_NAME", "")}, '
                'open(os.environ["RESULT"], "w"))\n')
            allocate.chmod(0o755)
            base = {k: v for k, v in os.environ.items() if k not in ('NICO_LOCAL_VPC_WAIT_SECONDS', 'FAIL_STAGE')}
            base.update(CALL_LOG=str(root / 'calls'), RESULT=str(root / 'result'))
            expected = ['configure-service-uplink.py', 'configure-service-bgp.py',
                        'verify-service-bgp.py', 'verify-admin-routes.py', 'configure-tenant-login.py', 'allocate']
            for override in (None, '42'):
                env = dict(base)
                if override:
                    env['NICO_LOCAL_VPC_WAIT_SECONDS'] = override
                (root / 'calls').write_text('')
                result = subprocess.run(['bash', str(example / 'configure-tenant.sh')], env=env,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((root / 'calls').read_text().splitlines(), expected)
                self.assertEqual(json.loads((root / 'result').read_text()),
                    {'isolation': 'false', 'wait': override or '1800', 'token': 'fixture-token\n', 'refreshed': 'fixture-token\n', 'nvlink': ''})
            (root / 'calls').write_text('')
            (root / 'result').unlink()
            result = subprocess.run(['bash', str(example / 'configure-tenant.sh')],
                env=dict(base, FAIL_STAGE='verify-admin-routes.py'), capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 9)
            self.assertEqual((root / 'calls').read_text().splitlines(), expected[:-2])
            self.assertFalse((root / 'result').exists())


if __name__ == '__main__':
    unittest.main()
