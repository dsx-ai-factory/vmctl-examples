#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Discover the simulated NICo site and run the existing partition demo."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('inspect', 'create'))
    parser.add_argument('--guest', action='store_true', help='run inside the controller VM')
    parser.add_argument('--site-name', default='nico-local-dns-lab')
    parser.add_argument('--name', default='viz-svpc-demo')
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    auth_port, api_port = (30082, 30083) if args.guest else (28082, 28388)
    auth = f'http://127.0.0.1:{auth_port}'
    api = f'http://127.0.0.1:{api_port}/v2/org/ncx/nico'
    token_script = here / 'get-token.sh'
    if not token_script.is_file():
        token_script = here.parent / 'nico-local/get-token.sh'
    token = subprocess.run(
        ['bash', str(token_script)], capture_output=True, text=True, check=True,
        env={**os.environ, 'NICO_LOCAL_KEYCLOAK_ORIGIN': auth},
    ).stdout.strip()
    if not token:
        raise RuntimeError('lab authentication returned no token')
    request = urllib.request.Request(api + '/site?pageSize=100',
                                     headers={'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(request, timeout=30) as response:
        sites = json.load(response)
    if not isinstance(sites, list):
        raise RuntimeError('unexpected site list response')
    matches = [site for site in sites if site.get('name') == args.site_name]
    if len(matches) != 1:
        raise RuntimeError(f'expected one site named {args.site_name}; found {len(matches)}')
    print('Site:', matches[0]['name'], matches[0]['id'], flush=True)
    subprocess.run([
        sys.executable, str(here / 'partitions.py'), args.action,
        '--api', api, '--site', matches[0]['id'], '--name', args.name,
        '--evidence', str(args.evidence),
    ], input=token, text=True, check=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f'S-VPC demo failed: {error}', file=sys.stderr)
        sys.exit(1)
