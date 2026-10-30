#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Validate evidence returned by the extended stock-libibverbs guest probe."""
import json


PAIRED = ('rnr-exhaustion', 'retry-exhaustion', 'peer-qp-reset', 'qp-error-flush', 'rc-ordered',
          'boundary-sge', 'read-segmented', 'concurrent-qps', 'cq-overrun', 'qp-limits')


def validate(result, scenario, role):
    """Return a complete validated record; never accept a mere success marker."""
    if isinstance(result, str):
        result = json.loads(result)
    if not isinstance(result, dict) or role not in ('server', 'client'):
        raise ValueError('Extended probe needs one JSON object and a valid role')
    expected = dict(scenario=scenario, role=role, status='passed')
    if scenario == 'ud-drop':
        expected.update(bytes=1024, completion_status=0)
    else:
        expected.update(operations=0, bytes=0, completions=0, completion_status=0)
        if scenario in ('rnr-exhaustion', 'retry-exhaustion', 'peer-qp-reset', 'packet-loss', 'fabric-isolation'):
            expected['operations'] = 1
            if role == 'client':
                statuses = {'rnr-exhaustion': 13, 'peer-qp-reset': 5}
                expected.update(completions=1, completion_status=statuses.get(scenario, 12))
            if scenario == 'peer-qp-reset':
                expected.update(operations=2, bytes=1024, completions=1 if role == 'server' else 2,
                                warmup_completions=1, post_reset_submission=True,
                                pre_send_state='not_applicable' if role == 'server' else 'ERROR')
            if scenario in ('fabric-isolation', 'retry-exhaustion', 'peer-qp-reset'):
                server_state = 'RESET' if scenario == 'peer-qp-reset' else 'INIT'
                expected.update(guard_state=server_state if role == 'server' else 'not_applicable',
                                sentinel_unchanged=True)
                for field, maximum in (('local_qpn', 0xffffff), ('peer_qpn', 0xffffff),
                                       ('local_lid', 0xbfff), ('peer_lid', 0xbfff)):
                    value = result.get(field)
                    if type(value) is not int or not 0 < value <= maximum:
                        raise ValueError(f'Invalid guarded endpoint {field}')
                    expected[field] = value
        elif scenario == 'qp-error-flush':
            expected.update(operations=2, completions=2, completion_status=5)
        elif scenario in ('rc-ordered', 'concurrent-qps'):
            expected.update(operations=32, bytes=32768, completions=32)
        elif scenario == 'boundary-sge':
            expected.update(operations=22, bytes=48128, completions=22 if role == 'client' else 0)
        elif scenario == 'read-segmented':
            expected.update(operations=1, bytes=8192, completions=1 if role == 'client' else 0)
        elif scenario == 'cq-overrun':
            capacity = result.get('cq_capacity')
            if type(capacity) is not int or not 1 <= capacity <= 30:
                raise ValueError('Invalid CQ capacity')
            expected.update(operations=capacity + 2, bytes=1, cq_capacity=capacity,
                            async_event='CQ_ERR' if role == 'client' else 'not_applicable')
        elif scenario == 'qp-limits':
            count = result.get('allocated_qps')
            if type(count) is not int or not 1 <= count <= 1024:
                raise ValueError('Invalid measured QP capacity')
            expected.update(operations=count * 2, allocated_qps=count, capacity_recovered=True)
        elif scenario == 'peer-loss':
            if role != 'client':
                raise ValueError('Peer loss needs successful traffic followed by a client failure CQE')
            expected.update(operations=2, completions=2, bytes=64,
                            completion_status=12, ready_after_completions=1,
                            pending_wr_id=2, pending_evidence='rnr-counter-roundtrip',
                            pending_admitted=True)
        else:
            raise ValueError(f'Unknown extended probe scenario: {scenario}')
    if result.keys() != expected.keys():
        raise ValueError(f'Extended probe fields differ: expected {sorted(expected)}, got {sorted(result)}')
    for field, value in expected.items():
        if type(result[field]) is not type(value) or result[field] != value:
            raise ValueError(f'Unexpected {scenario} {role} {field}: {result[field]!r}; expected {value!r}')
    return result
