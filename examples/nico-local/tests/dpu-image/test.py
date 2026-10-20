#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Child recipes customize an already-native parent; they do not build an OS."""
import os
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(os.environ.get('DPU_EXAMPLES_TEST_SOURCE', Path(__file__).resolve().parents[4]))


class NativeConsumers(unittest.TestCase):
    def test_children_only_install_site_configuration(self):
        for relative in ('examples/nico-local/dpu/build', 'examples/dpf/images/dpu'):
            with self.subTest(image=relative):
                directory = ROOT / relative
                recipe = (directory / 'Image.pkr.hcl').read_text()
                self.assertIn('vm_from = "library/dpu:latest"', recipe)
                self.assertIn('native-v1', recipe)
                sources = re.findall(r'^\s*source\s*=\s*"([^"]+)"', recipe, re.M)
                self.assertEqual([s for s in sources if not s.startswith('github.com/')], ['01-nico-local-debug.conf'])
                for removed in ('remove-software-stack', 'install-kubernetes', 'install-doca', 'go build',
                                'nico_scout_binary', 'nico_local_firmware_media_binary', 'apt-get', 'dkms '):
                    self.assertNotIn(removed, recipe)
                for removed in ('remove-software-stack.sh', 'native-ovs.sh', 'install-kubernetes.sh', 'run-scout.sh'):
                    self.assertFalse((directory / removed).exists())
                boot = re.search(r'content\s*=\s*<<-SCRIPT\n(.*?)\n    SCRIPT', recipe, re.S).group(1)
                boot = '\n'.join(line.removeprefix('      ') for line in boot.splitlines()).replace('$${', '${')
                subprocess.run(['sh', '-n'], input=boot, text=True, check=True)
                self.assertEqual(boot.strip(), '#!/bin/sh\nset -eu\nexec /usr/local/libexec/vm-dpu-first-boot')
                self.assertIn("NICO_BOOTSTRAP_SERVICE_GATEWAY='192.168.50.250'", recipe)

    def test_dpf_build_does_not_compile_or_force_rebuild_dpu_payload(self):
        script = (ROOT / 'examples/dpf/build.sh').read_text()
        for retired in ('library/nico/build-scout.sh', 'go build', 'PKR_VAR_nico_scout_binary',
                        'vm build --no-cache -t library/dpu', 'vm build --no-cache -t dpf/dpu-os'):
            self.assertNotIn(retired, script)
        self.assertIn('vm build -t dpf/dpu-os', script)


if __name__ == '__main__':
    unittest.main()
