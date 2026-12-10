#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('stage_daemon', Path(__file__).with_name('stage-daemon.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DaemonInputsTest(unittest.TestCase):
    def test_repeated_staging_tracks_source_changes_and_removed_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'guest', root / 'image/guest'
            source.mkdir()
            for name in ('build.sh', 'source.env', 'prepare-source.py', 'src/rshim_dma.c',
                         'src/rshim_dma.h', 'src/rshim_dma_vfio.c', 'src/rshim_dma_vfio.h', 'obsolete.h'):
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                (source / name).write_text(name + '\n')
            module.stage(source, destination)
            initial = {str(p.relative_to(destination)): p.read_bytes() for p in destination.rglob('*') if p.is_file()}
            module.stage(source, destination)
            self.assertEqual(initial, {str(p.relative_to(destination)): p.read_bytes() for p in destination.rglob('*') if p.is_file()})
            (source / 'src/rshim_dma.c').write_text('changed source\n')
            (source / 'obsolete.h').unlink()
            module.stage(source, destination)
            self.assertEqual((destination / 'src/rshim_dma.c').read_text(), 'changed source\n')
            self.assertFalse((destination / 'obsolete.h').exists())
            self.assertTrue(all(not p.is_symlink() for p in destination.rglob('*')))

    def test_missing_core_extension_fails_before_creating_context(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, 'missing RShim DMA build input'):
                module.stage(root / 'old-core', root / 'image')
            self.assertFalse((root / 'image').exists())


if __name__ == '__main__':
    unittest.main()
