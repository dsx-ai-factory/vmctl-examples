#!/usr/bin/env python3
"""Create and inspect the two NICo Spectrum-X partitions used by the demo.

Read a lab REST bearer token from stdin. Never persist the token in evidence.
This controls partition allocation only; it does not prove packet isolation.
"""
import argparse
import json
import re
import uuid
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['inspect', 'create'])
    parser.add_argument('--api', required=True, help='REST base ending in /v2/org/ORG/nico')
    parser.add_argument('--site', required=True)
    parser.add_argument('--name', default='cx9-svpc-demo')
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--wait', type=int, default=600)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,60}", args.name):
        parser.error("name must be 2-61 lowercase letters, digits or hyphens")
    try:
        uuid.UUID(args.site)
    except ValueError:
        parser.error("site must be a UUID")
    if args.wait < 0:
        parser.error("wait must be nonnegative")
    token = sys.stdin.read().strip()
    if not token:
        parser.error('bearer token required on stdin')
    args.evidence.mkdir(parents=True, exist_ok=True)

    def request(method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(args.api.rstrip('/') + path, data=data, method=method,
                                     headers={'Authorization': 'Bearer ' + token,
                                              'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            # Do not dump arbitrary server bodies or request headers into logs.
            raise RuntimeError(f'{method} {path}: HTTP {error.code}') from None

    names = [args.name + '-a', args.name + '-b']
    objects = []
    for name in names:
        query = urllib.parse.urlencode({'siteId': args.site, 'name': name, 'pageSize': 100})
        found = request('GET', '/spectrumx-partition?' + query)
        if not isinstance(found, list):
            raise RuntimeError('unexpected partition list response')
        found = [x for x in found if x.get('siteId') == args.site and x.get('name') == name]
        if len(found) > 1:
            raise RuntimeError(f'ambiguous partition name: {name}')
        if found:
            obj = found[0]
            if obj.get('labels', {}).get('demo') != args.name:
                raise RuntimeError(f'{name} exists but is not owned by this demo')
        elif args.action == 'create':
            obj = request('POST', '/spectrumx-partition', {
                'name': name, 'siteId': args.site,
                'description': 'Mock CX9 S-VPC demo partition',
                'labels': {'demo': args.name},
            })
        else:
            raise RuntimeError(f'partition missing: {name}')
        # Save each success immediately so a partial run remains reviewable.
        (args.evidence / (name + '.json')).write_text(json.dumps(obj, indent=2) + '\n')
        objects.append(obj)
    deadline = time.monotonic() + args.wait
    previous = None
    while True:
        objects = [request('GET', '/spectrumx-partition/' + urllib.parse.quote(x['id'], safe=''))
                   for x in objects]
        (args.evidence / 'partitions.json').write_text(json.dumps(objects, indent=2) + '\n')
        summary = [{k: x.get(k) for k in ['id', 'name', 'vni', 'status']} for x in objects]
        if summary != previous:
            print(json.dumps(summary), flush=True)
            previous = summary
        if all(x.get('status') == 'Ready' for x in objects):
            vnis = [x.get('vni') for x in objects]
            if any(not isinstance(v, int) or not 0 < v < 2**24 for v in vnis) or len(set(vnis)) != 2:
                raise RuntimeError('partitions must have distinct nonzero 24-bit VNIs')
            print('PASS: NICo allocated two partitions; datapath verification still required')
            return
        if any(x.get('status') == 'Error' for x in objects) or time.monotonic() >= deadline:
            raise RuntimeError('partitions did not become Ready; see evidence')
        time.sleep(3)


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
