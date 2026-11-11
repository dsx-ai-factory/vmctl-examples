# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import runpy
from pathlib import Path
import unittest

needs = runpy.run_path(str(Path(__file__).with_name('initialize-cx9-firmware.py')))['needs_initialization']
MAC = '02:60:01:00:00:10'
BASE = 'Image type: FS5\nBase MAC: 026001000010            1\nPSID: MT_0000001774\n'

class FactoryTest(unittest.TestCase):
    def test_empty_flash_is_initialized_and_matching_flash_is_preserved(self):
        self.assertTrue(needs(BASE, MAC))
        self.assertTrue(needs(BASE + 'FW Version: 0.0.0\n', MAC))
        self.assertFalse(needs(BASE + 'FW Version: 82.48.1886\n', MAC))

    def test_wrong_board_or_existing_release_is_rejected(self):
        for query in [BASE.replace('026001000010', '026002000010'),
                      BASE.replace('MT_0000001774', 'OTHER'),
                      BASE + 'FW Version: 82.49.1\n', '']:
            with self.subTest(query=query), self.assertRaises(ValueError):
                needs(query, MAC)

if __name__ == '__main__':
    unittest.main()
