#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('stock_bfb', Path(__file__).with_name('stock-bfb.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class BFBTest(unittest.TestCase):
    def test_verifies_without_python_311_file_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'vendor.bfb'
            for payload in (b'', b'vendor payload' * 100000):
                with self.subTest(size=len(payload)):
                    path.write_bytes(payload)
                    with patch.dict(hashlib.__dict__):
                        hashlib.__dict__.pop('file_digest', None)
                        module.verify(path, hashlib.sha256(payload).hexdigest())

    def test_reuses_verified_cache_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'vendor.bfb'
            path.write_bytes(b'vendor payload')
            pin = dict(filename=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            with patch.object(module.subprocess, 'run') as run:
                self.assertEqual(module.fetch(directory, pin), path)
                run.assert_not_called()

    def test_corrupt_cache_is_rejected_without_overwriting_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'vendor.bfb'
            path.write_bytes(b'corrupt')
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                module.fetch(directory, dict(filename=path.name, sha256='0' * 64))
            self.assertEqual(path.read_bytes(), b'corrupt')

    def test_bad_download_is_not_published(self):
        with tempfile.TemporaryDirectory() as directory:
            def download(command, **kwargs):
                Path(command[command.index('--output') + 1]).write_bytes(b'bad download')
            with patch.object(module.subprocess, 'run', side_effect=download):
                with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                    module.fetch(directory, dict(filename='vendor.bfb', sha256='0' * 64,
                                                 url='https://example.invalid/vendor.bfb'))
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
