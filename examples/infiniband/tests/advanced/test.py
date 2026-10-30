#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Reject incomplete or contradictory extended-probe evidence without VMs."""
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('advanced_results',
                                             Path(__file__).resolve().parents[2] / 'advanced_results.py')
RESULTS = importlib.util.module_from_spec(spec)
spec.loader.exec_module(RESULTS)


class EvidenceTests(unittest.TestCase):
    def test_expected_rnr_error_is_required(self):
        evidence = dict(scenario='rnr-exhaustion', role='client', status='passed',
                        operations=1, bytes=0, completions=1, completion_status=13)
        self.assertEqual(RESULTS.validate(json.dumps(evidence), 'rnr-exhaustion', 'client'), evidence)
        for replacement in (0, 5, 12, True):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                RESULTS.validate(dict(evidence, completion_status=replacement), 'rnr-exhaustion', 'client')

    def test_packet_loss_requires_ack_retry_exhaustion(self):
        evidence = dict(scenario='packet-loss', role='client', status='passed',
                        operations=1, bytes=0, completions=1, completion_status=12)
        RESULTS.validate(evidence, 'packet-loss', 'client')
        for status in (0, 5, 13):
            with self.subTest(status=status), self.assertRaises(ValueError):
                RESULTS.validate(dict(evidence, completion_status=status), 'packet-loss', 'client')

    def test_peer_reset_and_silent_init_guard_require_distinct_errors_and_states(self):
        for scenario, status, state in (('peer-qp-reset', 5, 'RESET'), ('retry-exhaustion', 12, 'INIT')):
            for role in ('client', 'server'):
                evidence = dict(scenario=scenario, role=role, status='passed', operations=1,
                                bytes=0, completions=1 if role == 'client' else 0,
                                completion_status=status if role == 'client' else 0,
                                guard_state=state if role == 'server' else 'not_applicable',
                                sentinel_unchanged=True, local_qpn=8, peer_qpn=9,
                                local_lid=2, peer_lid=1)
                if scenario == 'peer-qp-reset':
                    evidence.update(operations=2, bytes=1024, completions=1 if role == 'server' else 2,
                                    warmup_completions=1, post_reset_submission=True,
                                    pre_send_state='not_applicable' if role == 'server' else 'ERROR')
                with self.subTest(scenario=scenario, role=role):
                    RESULTS.validate(evidence, scenario, role)
                    changes = [{'sentinel_unchanged': False}, {'local_qpn': 0}, {'peer_lid': True},
                               {'completions': evidence['completions'] + 1}]
                    if scenario == 'peer-qp-reset':
                        changes.extend(({'warmup_completions': 0}, {'bytes': 0}, {'operations': 1},
                                        {'post_reset_submission': False}, {'post_reset_submission': 1},
                                        {'pre_send_state': 'RTS'}))
                    if role == 'server':
                        changes.append({'guard_state': 'INIT' if state == 'RESET' else 'RESET'})
                    else:
                        changes.extend({'completion_status': wrong} for wrong in (0, 5, 12, 13) if wrong != status)
                    for change in changes:
                        with self.subTest(change=change), self.assertRaises(ValueError):
                            RESULTS.validate(dict(evidence, **change), scenario, role)
                    if scenario == 'peer-qp-reset':
                        for field in ('warmup_completions', 'post_reset_submission', 'pre_send_state'):
                            missing = dict(evidence)
                            del missing[field]
                            with self.subTest(missing=field), self.assertRaises(ValueError):
                                RESULTS.validate(missing, scenario, role)

    def test_ordered_delivery_requires_all_work(self):
        evidence = dict(scenario='rc-ordered', role='server', status='passed',
                        operations=32, bytes=32768, completions=32, completion_status=0)
        RESULTS.validate(evidence, 'rc-ordered', 'server')
        for field in ('operations', 'bytes', 'completions'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                RESULTS.validate(dict(evidence, **{field: evidence[field] - 1}), 'rc-ordered', 'server')

    def test_cq_overrun_needs_its_actual_async_event(self):
        evidence = dict(scenario='cq-overrun', role='client', status='passed',
                        operations=5, bytes=1, completions=0, completion_status=0,
                        cq_capacity=3, async_event='CQ_ERR')
        RESULTS.validate(evidence, 'cq-overrun', 'client')
        for change in ({'async_event': 'timeout'}, {'async_event': 'QP_FATAL'}, {'operations': 3}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                RESULTS.validate(dict(evidence, **change), 'cq-overrun', 'client')

    def test_segmented_read_requires_the_full_eight_kibibytes(self):
        evidence = dict(scenario='read-segmented', role='client', status='passed',
                        operations=1, bytes=8192, completions=1, completion_status=0)
        RESULTS.validate(evidence, 'read-segmented', 'client')
        for change in ({'bytes': 1024}, {'completions': 0}, {'completion_status': 12}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                RESULTS.validate(dict(evidence, **change), 'read-segmented', 'client')

    def test_isolation_needs_guard_and_endpoint_evidence(self):
        evidence = dict(scenario='fabric-isolation', role='server', status='passed',
                        operations=1, bytes=0, completions=0, completion_status=0,
                        guard_state='INIT', sentinel_unchanged=True,
                        local_qpn=8, peer_qpn=9, local_lid=2, peer_lid=1)
        RESULTS.validate(evidence, 'fabric-isolation', 'server')
        for change in ({'sentinel_unchanged': False}, {'local_qpn': 0}, {'local_lid': 0xc000},
                       {'guard_state': 'RTS'}, {'sentinel_unchanged': 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                RESULTS.validate(dict(evidence, **change), 'fabric-isolation', 'server')

    def test_peer_loss_cannot_pass_without_successful_traffic(self):
        evidence = dict(scenario='peer-loss', role='client', status='passed', operations=2,
                        bytes=64, completions=2, completion_status=12, ready_after_completions=1,
                        pending_wr_id=2, pending_evidence='rnr-counter-roundtrip', pending_admitted=True)
        RESULTS.validate(evidence, 'peer-loss', 'client')
        for change in ({'operations': 1}, {'bytes': 128}, {'completion_status': 0}, {'completions': 3},
                       {'ready_after_completions': 0}, {'pending_admitted': False}, {'pending_admitted': 1},
                       {'pending_wr_id': 1}, {'pending_evidence': 'posted-only'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                RESULTS.validate(dict(evidence, **change), 'peer-loss', 'client')
        for field in ('pending_admitted', 'pending_wr_id', 'pending_evidence'):
            missing = dict(evidence)
            del missing[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                RESULTS.validate(missing, 'peer-loss', 'client')

    def test_partial_or_extra_records_are_rejected(self):
        evidence = dict(scenario='ud-drop', role='server', status='passed', bytes=1024, completion_status=0)
        RESULTS.validate(evidence, 'ud-drop', 'server')
        for invalid in ({'status': 'passed'}, dict(evidence, skipped=True), [evidence],
                        dict(evidence, bytes=True), dict(evidence, role='client')):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                RESULTS.validate(invalid, 'ud-drop', 'server')


if __name__ == '__main__':
    unittest.main(verbosity=2)
