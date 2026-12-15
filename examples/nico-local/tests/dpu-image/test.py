#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""The stock BFB is the only DPU OS payload."""
from pathlib import Path
import unittest

EXAMPLE = Path(__file__).resolve().parents[2]


class StockDPU(unittest.TestCase):
    def test_stock_payload_and_empty_target(self):
        prepare = (EXAMPLE / 'prepare.sh').read_text()
        self.assertIn('examples/rshim/stock-bfb.py', prepare)
        self.assertIn('nico-local-dpf/dpu-target', prepare)
        for obsolete in ('library/dpu', 'nico-local-dpf/dpu-os', 'dpu-image.vmi'):
            self.assertNotIn(obsolete, prepare)
        self.assertFalse((EXAMPLE / 'dpu/build/Image.pkr.hcl').exists())


if __name__ == '__main__':
    unittest.main()
