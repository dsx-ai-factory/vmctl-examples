#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
import re
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('prepare_root', HERE / 'prepare-root.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RootContextTest(unittest.TestCase):
    def test_native_recipe_has_local_inputs_and_separate_diagnostics(self):
        source = HERE.parents[1] / 'library/roots/ubuntu-26.04-arm64'
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / 'context'
            module.prepare(source, target)
            recipe = (target / 'Image.pkr.hcl').read_text()
            for field in ('cpu_model', 'accelerator'):
                self.assertRegex(recipe, rf'(?m)^  {field}\s*=\s*var\.qemu_{field}$')
            for name in ('first-boot.sh', 'provision.sh'):
                self.assertEqual((target / name).read_bytes(), (source / name).read_bytes())
                self.assertNotIn(f'"../{name}"', recipe)
            serial = Path(re.search(r'\["-serial", "file:([^"]+)"', recipe).group(1))
            output = Path(re.search(r'output_directory\s*=\s*"([^"]+)"', recipe).group(1))
            self.assertFalse(serial.is_absolute())
            self.assertNotIn(output, serial.parents)
            self.assertTrue((target / serial.parent).is_dir())


if __name__ == '__main__':
    unittest.main()
