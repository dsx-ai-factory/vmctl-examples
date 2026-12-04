#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Compare bounded GET probes through host forwarding and controller-local REST."""
import argparse
import json
import re
import subprocess
import sys
from urllib.parse import urlsplit


def validate_url(value):
    parsed = urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('probe URL must be HTTP(S) without credentials, query or fragment')
    return value


def probe(url, token, controller=False):
    validate_url(url)
    if token and not re.fullmatch(r'[A-Za-z0-9._~+/=-]+', token):
        raise ValueError('invalid bearer-token characters')
    command = ['curl', '--config', '-', '--silent', '--output', '/dev/null',
               '--connect-timeout', '3', '--max-time', '8',
               '--write-out', '%{http_code} %{time_connect} %{time_starttransfer} %{time_total}',
               '--request', 'GET', url]
    if controller:
        command = ['vm', 'shell', 'nico-local-dpf-nico', '--', *command]
    config = f'header = "Authorization: Bearer {token}"\n' if token else ''
    try:
        result = subprocess.run(command, input=config, text=True, capture_output=True, timeout=12)
    except subprocess.TimeoutExpired:
        return {'outcome': 'outer-timeout'}
    # Never return curl stderr, response bodies, headers, URLs or token values.
    fields = result.stdout.split()
    observation = {'exit_code': result.returncode}
    if len(fields) == 4:
        try:
            status = int(fields[0])
            if not 0 <= status <= 599:
                raise ValueError('invalid status')
            observation.update(http_status=status, connect_seconds=float(fields[1]),
                first_byte_seconds=float(fields[2]), total_seconds=float(fields[3]))
        except ValueError:
            observation['outcome'] = 'invalid-timing-output'
    else:
        observation['outcome'] = 'missing-timing-output'
    return observation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--forwarded-url', required=True)
    parser.add_argument('--direct-url', required=True)
    parser.add_argument('--samples', type=int, choices=range(1, 101), default=20)
    parser.add_argument('--token-stdin', action='store_true', help='read one bearer token; never print it')
    options = parser.parse_args()
    try:
        validate_url(options.forwarded_url)
        validate_url(options.direct_url)
        token = sys.stdin.readline().strip() if options.token_stdin else ''
        if options.token_stdin and not token:
            raise ValueError('empty bearer token')
        for sample in range(options.samples):
            for label, url, controller in [('forwarded', options.forwarded_url, False),
                                           ('controller-local', options.direct_url, True)]:
                print(json.dumps({'sample': sample, 'path': label,
                                  **probe(url, token, controller)}), flush=True)
    except ValueError as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
