# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Strict result parsing for unchanged upstream test runners."""
import re
import xml.etree.ElementTree as ET


def unittest_result(text, selector, exit_code, allowed_skip=None):
    summaries = re.findall(r'^Ran (\d+) tests? in .+$', text, re.MULTILINE)
    endings = re.findall(r'^(OK|FAILED)(?: \(([^\n]*)\))?\s*$', text, re.MULTILINE)
    identities = re.findall(r'^test_\w+ \((tests\.[\w.]+)\)', text, re.MULTILINE)
    if summaries != ['1'] or len(endings) != 1 or identities != [selector]:
        raise ValueError('Expected exactly one named unittest and one complete result summary')
    counts = {key: int(value) for key, value in re.findall(
        r'(failures|errors|skipped|expected failures|unexpected successes)=(\d+)', endings[0][1])}
    result = dict(tests=1, passed=0, failures=counts.get('failures', 0),
                  errors=counts.get('errors', 0), skipped=counts.get('skipped', 0))
    if counts.get('expected failures') or counts.get('unexpected successes'):
        return dict(result, status='failed', reason='Unexpected expected-failure or unexpected-success outcome')
    if exit_code != 0 or endings[0][0] != 'OK' or result['failures'] or result['errors']:
        return dict(result, status='failed')
    if result['skipped']:
        reasons = re.findall(r"\.\.\. skipped ['\"](.+)['\"]$", text, re.MULTILINE)
        if result['skipped'] != 1 or len(reasons) != 1:
            raise ValueError('Missing or ambiguous upstream skip reason')
        permitted = allowed_skip is not None and reasons[0] == allowed_skip['reason']
        return dict(result, status='allowed_skip' if permitted else 'skipped',
                    reason=reasons[0], skip_policy=allowed_skip)
    return dict(result, passed=1, status='passed')


def gtest_result(text, selector, exit_code):
    try:
        document = ET.fromstring(text)
    except ET.ParseError as error:
        raise ValueError('Malformed gtest XML: ' + str(error)) from error
    if document.tag != 'testsuites':
        raise ValueError('Expected the gtest testsuites root')
    cases = list(document.iter('testcase'))
    found = [case.attrib.get('classname', '') + '.' + case.attrib.get('name', '') for case in cases]
    if found != [selector] or int(document.get('tests', '-1')) != 1:
        raise ValueError('Gtest XML inventory differs from the exact selected test')
    case = cases[0]
    skipped = list(case.iter('skipped'))
    failures = list(case.iter('failure'))
    errors = list(case.iter('error'))
    result = dict(tests=1, passed=0, failures=len(failures), errors=len(errors), skipped=len(skipped))
    if exit_code != 0 or failures or errors or int(document.get('failures', '0')) or int(document.get('errors', '0')):
        return dict(result, status='failed')
    if skipped:
        return dict(result, status='skipped', reason='; '.join(node.get('message', node.text or '') for node in skipped))
    if case.get('status') != 'run' or case.get('result') != 'completed' or int(document.get('disabled', '0')):
        raise ValueError('Gtest case did not run to completion')
    return dict(result, passed=1, status='passed')


def summarize(cases):
    counts = {status: sum(case['status'] == status for case in cases)
              for status in ('passed', 'allowed_skip', 'skipped', 'failed', 'timed_out', 'interrupted')}
    if not cases or sum(counts.values()) != len(cases) or counts['passed'] == 0:
        status = 'failed'
    elif any(counts[key] for key in ('skipped', 'failed', 'timed_out', 'interrupted')):
        status = 'failed'
    else:
        status = 'passed_with_skips' if counts['allowed_skip'] else 'passed'
    return dict(status=status, counts=counts, tests=len(cases))
