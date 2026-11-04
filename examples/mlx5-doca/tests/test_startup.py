#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Exercise startup failure cleanup without creating VMs."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

class StartupCleanup(unittest.TestCase):
    def exercise(self, failure):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            fake=root/"vm"
            fake.write_text("""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["DCA_TEST_CALLS"], "a") as output:
    output.write(json.dumps(sys.argv[1:])+"\\n")
args=sys.argv[1:]
if args[0] == "cp" and args[-1].split(":")[0] not in ("mlx5-doca-host", "mlx5-doca-peer"):
    sys.exit(34)
if os.environ["DCA_TEST_FAILURE"] == "up" and args[:2] == ["stack", "up"]:
    sys.exit(31)
if os.environ["DCA_TEST_FAILURE"] == "prepare" and args[-1:] == ["mlx5-flow-prepare"]:
    sys.exit(32)
""")
            fake.chmod(0o755)
            calls=root/"calls"
            env=dict(os.environ, PATH=str(root)+os.pathsep+os.environ["PATH"],
                     DCA_TEST_CALLS=str(calls),DCA_TEST_FAILURE=failure)
            script=Path(__file__).resolve().parents[1]/"up.sh"
            result=subprocess.run(["bash",str(script)],env=env,capture_output=True,text=True)
            return result, [json.loads(line) for line in calls.read_text().splitlines()]

    def test_failed_stack_start_removes_partial_resources(self):
        result,calls=self.exercise("up")
        self.assertEqual(result.returncode,31,result.stderr)
        self.assertEqual(sum(c[:2]==["stack","down"] for c in calls),1)
        self.assertEqual(calls[-1][:3],["stack","down","--force"])

    def test_guest_setup_failure_cleans_up(self):
        result,calls=self.exercise("prepare")
        self.assertEqual(result.returncode,32,result.stderr)
        self.assertEqual(sum(c[:2]==["stack","down"] for c in calls),1)
        self.assertEqual(calls[-1][:3],["stack","down","--force"])

    def test_success_keeps_requested_demo_running(self):
        result,calls=self.exercise("")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse(any(c[:2]==["stack","down"] for c in calls))

if __name__=="__main__":
    unittest.main()
