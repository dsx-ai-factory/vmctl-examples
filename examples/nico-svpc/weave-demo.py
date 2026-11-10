#!/usr/bin/env python3
"""Exercise NICo-allocated VNIs with a lab adapter calling stock Weave.

Run on the vmctl host. This adapter does not onboard machines or replace the
NICo instance/DPU-agent workflow. It owns only its labeled Weave objects in the
four nico-svpc VMs. All attachment changes are restored to partition A on exit.
"""
import argparse
import json
import subprocess
import time
import uuid
from pathlib import Path

OWNER = 'cx9-svpc-demo'


def command(*args, check=True, timeout=45):
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f'{args[0]} command failed: {result.stderr.strip()} {result.stdout.strip()}')
    return result


def guest(node, role, *args, **kwargs):
    return command('vm', 'shell', f'nico-svpc-{role}-{node}', '--', *args, **kwargs)


def weave(node, *args):
    output = guest(node, 'control', 'sudo', 'docker', 'exec', 'svpc-weave-flow',
                   '/vpcctl', *args).stdout
    return json.loads(output) if output.strip() else {}


def owned(obj):
    return obj.get('metadata', {}).get('userData', {}).get('demo') == OWNER


def check_attachment(node, obj):
    spec = obj.get('spec', {})
    if (not owned(obj) or obj['metadata']['id'] != OWNER + '-host-' + node
            or spec.get('nicId') != '02:00:00:09:60:0' + ('1' if node == 'a' else '2')
            or spec.get('attachmentType') != 'ATTACHMENT_TYPE_OVS'
            or spec.get('attachmentOvs', {}).get('bridgeName') != 'br-host'
            or spec.get('vnetId') not in (OWNER + '-a', OWNER + '-b')):
        raise RuntimeError(f'{node}: foreign or conflicting attachment; inspect before proceeding')


def objects(node, kind):
    key = 'virtualNetworks' if kind == 'vnet' else 'virtualNetworkAttachments'
    return weave(node, 'list-' + kind).get(key, [])


def ready(node, kind, identity):
    key = 'virtualNetwork' if kind == 'vnet' else 'virtualNetworkAttachment'
    deadline = time.monotonic() + 45
    while True:
        obj = weave(node, 'get-' + kind, '--id', identity)[key]
        if obj.get('status', {}).get('state', {}).get('phase') == 'PHASE_READY':
            return obj
        if time.monotonic() >= deadline:
            raise RuntimeError(f'{node}/{identity} not Ready: {obj.get("status")}')
        time.sleep(1)


def set_attachment(node, partition):
    identity = OWNER + '-host-' + node
    matches = [x for x in objects(node, 'attachment') if x['metadata']['id'] == identity]
    if matches:
        obj = matches[0]
        check_attachment(node, obj)
        if partition and obj['spec']['vnetId'] == partition['name']:
            return ready(node, 'attachment', identity)
        weave(node, 'delete-attachment', '--id', identity)
    if partition is None:
        return None
    weave(node, 'create-attachment', '--id', identity, '--vnet-id', partition['name'],
          '--type', 'ovs', '--nic-id', '02:00:00:09:60:0' + ('1' if node == 'a' else '2'),
          '--ovs-bridge-name', 'br-host', '--user-data',
          f'demo={OWNER},partition_id={partition["id"]}')
    return ready(node, 'attachment', identity)


def restore_attachments(partition):
    errors = []
    for node in ('a', 'b'):
        try:
            set_attachment(node, partition)
        except Exception as error:
            errors.append(f'{node}: {error}')
    if errors:
        raise RuntimeError('attachment restoration needs attention: ' + '; '.join(errors))


def ping_pair(evidence, stage, expected):
    for node in ('a', 'b'):
        (evidence / f'{stage}-{node}-attachments.json').write_text(
            json.dumps(objects(node, 'attachment'), indent=2) + '\n')
        ports = guest(node, 'control', 'sudo', 'ovs-vsctl', '--format=json',
                      '--columns=name,ofport,error', 'list', 'Interface').stdout
        (evidence / f'{stage}-{node}-ports.json').write_text(ports)
        for name, ofport, error in json.loads(ports)['data']:
            if not isinstance(ofport, int) or ofport < 0 or error != ['set', []]:
                raise RuntimeError(f'{stage}: invalid OVS interface {node}/{name}: {error}')
    for node, peer in [('a', '10.26.0.3'), ('b', '10.26.0.1')]:
        deadline = time.monotonic() + 60
        attempt = 0
        while True:
            attempt += 1
            result = guest(node, 'host', 'ping', '-c', '5', '-W', '1', '-I', 'ens18np0', peer,
                           check=False, timeout=20)
            (evidence / f'{stage}-{node}-ping-{attempt}.txt').write_text(result.stdout + result.stderr)
            if expected:
                if result.returncode == 0 and '5 received' in result.stdout:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'{stage}: {node} positive forwarding did not converge')
                time.sleep(2)
            else:
                if result.returncode != 1 or '0 received' not in result.stdout:
                    raise RuntimeError(f'{stage}: {node} did not prove blocked forwarding')
                break
    if not expected:
        # Preserve proof that partition isolation, rather than a broken wire,
        # explains the failed overlay ping. Keep host addresses/routes intact.
        result = guest('a', 'control', 'ping', '-c', '3', '-W', '1', '-I',
                       'br-underlay0', '10.250.0.3')
        (evidence / f'{stage}-underlay.txt').write_text(result.stdout)
        if '3 received' not in result.stdout:
            raise RuntimeError('underlay lost packets during isolation check')
    print(f'PASS {stage}: overlay {"forwards" if expected else "blocked"}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--partitions', type=Path, required=True,
                        help='fresh partitions.json from partitions.py inspect')
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args()
    partitions = json.loads(args.partitions.read_text())
    if len(partitions) != 2:
        raise RuntimeError('need exactly two NICo partitions')
    partitions.sort(key=lambda x: x['name'])
    for suffix, part in zip(('a', 'b'), partitions):
        uuid.UUID(part['id'])
        uuid.UUID(part['siteId'])
        if (part['name'] != OWNER + '-' + suffix or part['status'] != 'Ready'
                or part.get('labels', {}).get('demo') != OWNER
                or type(part['vni']) is not int or not 0 < part['vni'] <= 1048575):
            raise RuntimeError('partition identity, ownership, readiness or Weave VNI range invalid')
    if partitions[0]['vni'] == partitions[1]['vni'] or partitions[0]['siteId'] != partitions[1]['siteId']:
        raise RuntimeError('need separate VNIs from the same site')
    args.evidence.mkdir(parents=True, exist_ok=True)
    (args.evidence / 'source-partitions.json').write_text(json.dumps(partitions, indent=2) + '\n')
    for node in ('a', 'b'):
        host_mac = guest(node, 'host', 'cat', '/sys/class/net/ens18np0/address').stdout.strip()
        expected = '02:00:00:09:60:0' + ('1' if node == 'a' else '2')
        if host_mac != expected:
            raise RuntimeError(f'{node}: wrong modeled host identity')
        for obj in objects(node, 'attachment'):
            check_attachment(node, obj)
        existing = {x['metadata']['id']: x for x in objects(node, 'vnet')}
        for part in partitions:
            obj = existing.get(part['name'])
            if obj:
                if (not owned(obj) or obj['spec']['vni'] != part['vni']
                        or obj['spec']['subnetIpv4'] != '10.16.0.0/12'
                        or obj['metadata']['userData'].get('partition_id') != part['id']
                        or obj['metadata']['userData'].get('site_id') != part['siteId']):
                    raise RuntimeError(f'{node}: conflicting virtual network {part["name"]}')
            else:
                weave(node, 'create-vnet', '--id', part['name'], '--subnet-v4', '10.16.0.0/12',
                      '--vni', str(part['vni']), '--user-data',
                      f'demo={OWNER},partition_id={part["id"]},site_id={part["siteId"]}')
            ready(node, 'vnet', part['name'])
    try:
        for node in ('a', 'b'):
            set_attachment(node, partitions[0])
            guest(node, 'host', 'sudo', 'networkctl', 'reconfigure', 'ens18np0')
        time.sleep(3)
        ping_pair(args.evidence, 'same-partition', True)
        set_attachment('b', partitions[1])
        ping_pair(args.evidence, 'cross-partition', False)
        set_attachment('b', partitions[0])
        ping_pair(args.evidence, 'restored', True)
        set_attachment('b', None)
        ping_pair(args.evidence, 'withdrawn', False)
    finally:
        restore_attachments(partitions[0])
    ping_pair(args.evidence, 'final-restored', True)
    for node in ('a', 'b'):
        guest(node, 'control', 'sudo', 'docker', 'restart', 'svpc-weave-flow')
        ready(node, 'attachment', OWNER + '-host-' + node)
    ping_pair(args.evidence, 'service-restart', True)
    print('PASS: NICo-allocated VNIs through the lab adapter and stock Weave; '
          'NICo instance/DPU-agent integration and RDMA require separate evidence')


if __name__ == '__main__':
    main()
