#!/usr/bin/python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('guest_ready', Path(__file__).with_name('guest-ready.py'))
guest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guest)


class GuestReadyTest(unittest.TestCase):
    def test_writes_only_matching_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dev = root / '0000:01:00.0'
            dev.mkdir()
            (dev / 'vendor').write_text('0x1af4\n')
            (dev / 'device').write_text('0x10f5\n')
            (dev / 'enable').write_text('0\n')
            (dev / 'resource0').write_bytes(bytes(4096))
            guest.signal_ready(root)
            self.assertEqual((dev / 'enable').read_text(), '1\n')
            self.assertEqual((dev / 'resource0').read_bytes()[:4], bytes([5, 0, 0, 0]))
            dev2 = root / '0000:02:00.0'
            dev2.mkdir()
            (dev2 / 'vendor').write_text('0x1af4\n')
            (dev2 / 'device').write_text('0x10f5\n')
            with self.assertRaises(RuntimeError):
                guest.signal_ready(root)

    def test_missing_device_is_not_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                guest.signal_ready(Path(tmp))


if __name__ == '__main__':
    unittest.main()
