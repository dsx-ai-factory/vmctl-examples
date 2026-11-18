#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Controller-side NICo recording commands. Authentication stays in memory."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

API = 'http://127.0.0.1:30083/v2/org/ncx/nico'
FIELDS = ('id', 'name', 'siteId', 'status', 'vni', 'machineId', 'spectrumXAttachments',
          'spectrumXPartitionId', 'device', 'deviceInstance', 'attachmentType', 'virtualFunctionId')

def visible(value):
    if isinstance(value, list):
        return [visible(x) for x in value]
    if isinstance(value, dict):
        return {k: visible(value[k]) for k in FIELDS if k in value}
    return value

def display(value):
    if isinstance(value, dict) and 'spectrumXAttachments' in value:
        head={k:v for k,v in value.items() if k!='spectrumXAttachments'}
        print(json.dumps(head),flush=True)
        print('spectrumXAttachments:',flush=True)
        for x in value['spectrumXAttachments']:
            print(json.dumps({k:x[k] for k in ('deviceInstance','spectrumXPartitionId','status') if k in x}),flush=True)
    else:
        print(json.dumps(value,indent=2),flush=True)

def validate_instance(obj, site, instance):
    if obj.get('id') != instance or obj.get('siteId') != site:
        raise RuntimeError('instance identity or site does not match the requested lab')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('create', 'show', 'assign'))
    parser.add_argument('--host', type=int, choices=(1, 2))
    parser.add_argument('--partition', choices=('a', 'b'))
    parser.add_argument('--name', default='viz-svpc-recording-20261117')
    parser.add_argument('--evidence', type=Path, default=Path('/tmp/viz-svpc-rdma-traffic'))
    parser.add_argument('--site-id', required=True)
    parser.add_argument('--instance-1', required=True)
    parser.add_argument('--instance-2', required=True)
    parser.add_argument('--token-helper', required=True, type=Path)
    args = parser.parse_args()
    from uuid import UUID
    for value in (args.site_id, args.instance_1, args.instance_2):
        UUID(value)
    if args.instance_1 == args.instance_2:
        parser.error('host instances must be distinct')
    if not args.token_helper.is_file():
        parser.error('token helper must be an existing file')
    instances = {1: args.instance_1, 2: args.instance_2}
    if args.action == 'assign' and (not args.host or not args.partition):
        parser.error('assign requires --host and --partition')
    if not args.name.replace('-', '').isalnum() or len(args.name) > 60:
        parser.error('invalid partition name prefix')
    args.evidence.mkdir(parents=True, exist_ok=True)
    os.chmod(args.evidence, 0o700)
    token = subprocess.run(['bash', str(args.token_helper)], check=True,
        capture_output=True, text=True,
        env={**os.environ, 'NICO_LOCAL_KEYCLOAK_ORIGIN': 'http://127.0.0.1:30082'}).stdout.strip()
    if not token:
        raise RuntimeError('empty lab authentication token')

    def request(method, path, body=None, show=True):
        if show:
            print(method, '/v2/org/ncx/nico' + path, flush=True)
            if body is not None:
                if 'spectrumXAttachments' in body:
                    print('{\n  \"spectrumXAttachments\": [',flush=True)
                    rows=body['spectrumXAttachments']
                    for i,row in enumerate(rows):
                        print('    '+json.dumps(row)+(',' if i+1<len(rows) else ''),flush=True)
                    print('  ]\n}',flush=True)
                else:
                    print(json.dumps(body, indent=2), flush=True)
                time.sleep(min(5,max(0,float(os.environ.get('NICO_RECORDING_PACING','0')))))
        req = urllib.request.Request(API + path, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=120) as response:
                result = json.load(response)
                code = response.status
        except urllib.error.HTTPError as error:
            raise RuntimeError(f'{method} {path}: HTTP {error.code}') from None
        public = visible(result)
        if show:
            print('HTTP',code,flush=True)
            display(public)
        with (args.evidence / 'api.jsonl').open('a') as stream:
            stream.write(json.dumps({'method': method, 'path': path, 'request': body,
                                     'http_status': code, 'response': public}) + '\n')
        return result

    for instance in instances.values():
        validate_instance(request('GET', '/instance/' + instance), args.site_id, instance)

    if args.action == 'create':
        for suffix in ('a', 'b'):
            name = args.name + '-' + suffix
            found = request('GET', '/spectrumx-partition?' + urllib.parse.urlencode(
                {'siteId': args.site_id, 'name': name, 'pageSize': 100}))
            matches = [x for x in found if x.get('name') == name and x.get('siteId') == args.site_id]
            if len(matches) > 1:
                raise RuntimeError('ambiguous partition name')
            if matches:
                obj = matches[0]
                if obj.get('labels', {}).get('demo') != args.name:
                    raise RuntimeError('existing partition belongs to another workflow')
            else:
                obj = request('POST', '/spectrumx-partition', {'name': name, 'siteId': args.site_id,
                    'description': 'NICo ASTRA S-VPC RDMA recording', 'labels': {'demo': args.name}})
            (args.evidence / f'partition-{suffix}.json').write_text(json.dumps(visible(obj), indent=2) + '\n')
        deadline = time.monotonic() + 600
        objects = []
        previous_states = {}
        while time.monotonic() < deadline:
            objects = [request('GET', '/spectrumx-partition/' + json.loads(
                (args.evidence / f'partition-{s}.json').read_text())['id'], show=False) for s in ('a', 'b')]
            for obj in objects:
                if previous_states.get(obj['id']) != obj.get('status'):
                    print('GET /v2/org/ncx/nico/spectrumx-partition/' + obj['id'], flush=True)
                    print('HTTP 200', flush=True)
                    display(visible(obj))
                    previous_states[obj['id']] = obj.get('status')
            if all(x.get('status') == 'Ready' for x in objects):
                vnis = [x.get('vni') for x in objects]
                if any(not isinstance(x, int) or not 0 < x < 2**24 for x in vnis) or len(set(vnis)) != 2:
                    raise RuntimeError('invalid or duplicate VNIs')
                print(json.dumps(visible(objects), indent=2), flush=True)
                print('PASS: two NICo S-VPCs ready', flush=True)
                return
            if any(x.get('status') == 'Error' for x in objects):
                raise RuntimeError('partition entered Error state')
            time.sleep(3)
        raise RuntimeError('partition readiness timeout')
    if args.action == 'show':
        for suffix in ('a', 'b'):
            path = args.evidence / f'partition-{suffix}.json'
            if path.exists():
                request('GET', '/spectrumx-partition/' + json.loads(path.read_text())['id'])
        for instance in instances.values():
            request('GET', '/instance/' + instance)
        return
    target = json.loads((args.evidence / f'partition-{args.partition}.json').read_text())['id']
    partition = request('GET', '/spectrumx-partition/' + target)
    if partition.get('siteId') != args.site_id or partition.get('status') != 'Ready':
        raise RuntimeError('target partition must be Ready in the requested site')
    instance = instances[args.host]
    obj = request('GET', '/instance/' + instance)
    attachments = obj.get('spectrumXAttachments') or []
    if len(attachments) != 8 or len({(x.get('device'), x.get('deviceInstance')) for x in attachments}) != 8:
        raise RuntimeError('expected eight unique physical CX9 attachments; refusing replacement')
    fields = ('device', 'deviceInstance', 'attachmentType', 'virtualFunctionId')
    body = {'spectrumXAttachments': [{**{k: x[k] for k in fields if k in x},
              'spectrumXPartitionId': target} for x in attachments]}
    if any(x.get('attachmentType') != 'Physical' for x in body['spectrumXAttachments']):
        raise RuntimeError('unexpected nonphysical attachment')
    request('PATCH', '/instance/' + instance, body)
    print('Pending: new attachments; Deleting: previous attachments', flush=True)
    print('Polling GET /instance/' + instance + ' every 3 seconds', flush=True)
    started = time.monotonic()
    deadline = started + 600
    previous = None
    while time.monotonic() < deadline:
        obj = request('GET', '/instance/' + instance, show=False)
        attachments = obj.get('spectrumXAttachments') or []
        signature = (obj.get('status'), tuple(sorted((str(x.get('deviceInstance')), str(x.get('spectrumXPartitionId')), str(x.get('status'))) for x in attachments)))
        if signature != previous:
            print(f'GET /v2/org/ncx/nico/instance/{instance} (+{time.monotonic()-started:.0f}s)', flush=True)
            print('HTTP 200', flush=True)
            display(visible(obj))
            previous = signature
        if obj.get('status') == 'Ready' and len(attachments) == 8 and all(
                x.get('spectrumXPartitionId') == target and x.get('status') == 'Ready' for x in attachments):
            print(f'PASS: host {args.host} NICo attachments ready in S-VPC {args.partition.upper()}', flush=True)
            return
        if obj.get('status') == 'Error':
            raise RuntimeError('instance entered Error state')
        time.sleep(3)
    raise RuntimeError('instance attachment reconciliation timeout')

if __name__ == '__main__':
    main()
