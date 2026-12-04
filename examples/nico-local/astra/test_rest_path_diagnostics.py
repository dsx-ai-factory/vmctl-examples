# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('diagnostics', Path(__file__).with_name('diagnose-rest-path.py'))
diagnostics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diagnostics)


class RESTDiagnosticsTests(unittest.TestCase):
    def test_reset_and_authentication_are_distinct_and_credentials_stay_off_argv(self):
        for code, status in [(56, '000'), (0, '401'), (0, '200')]:
            with self.subTest(code=code, status=status):
                reply = subprocess.CompletedProcess([], code, status + ' 0.01 0.02 0.03', 'sensitive-body')
                with patch.object(diagnostics.subprocess, 'run', return_value=reply) as run:
                    result = diagnostics.probe('http://127.0.0.1:28388/v2/org/ncx/nico/site', 'private-token')
                self.assertEqual(result['exit_code'], code)
                self.assertEqual(result['http_status'], int(status))
                args, kwargs = run.call_args
                self.assertNotIn('private-token', ' '.join(args[0]))
                self.assertIn('private-token', kwargs['input'])
                self.assertNotIn('private-token', json.dumps(result))
                self.assertNotIn('sensitive-body', json.dumps(result))
                self.assertEqual(args[0][args[0].index('--request') + 1], 'GET')

    def test_controller_probe_uses_supported_guest_transport(self):
        reply = subprocess.CompletedProcess([], 0, '200 0 0 0', '')
        with patch.object(diagnostics.subprocess, 'run', return_value=reply) as run:
            diagnostics.probe('http://10.0.0.1:8388/v2/org/ncx/nico/site', '', controller=True)
        self.assertEqual(run.call_args.args[0][:4], ['vm', 'shell', 'nico-local-dpf-nico', '--'])

    def test_rejects_embedded_credentials_and_header_injection(self):
        for url in ['file:///etc/passwd', 'http://user:pass@example.com', 'http://example.com/?token=x']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                diagnostics.validate_url(url)
        with self.assertRaises(ValueError):
            diagnostics.probe('http://example.com', 'token\nheader = "x"')


if __name__ == '__main__':
    unittest.main()
