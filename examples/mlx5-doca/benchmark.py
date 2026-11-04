#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Measure receiver throughput on the same mlx5 path, using Linux TC or DOCA Flow."""
import argparse
import csv
import importlib.util
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('verify_flow', HERE / 'verify-flow.py')
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

def metrics(result):
    if 'error' in result:
        raise ValueError('iperf3 failed: ' + result['error'])
    receiver = result['end']['sum_received']
    sender = result['end']['sum_sent']
    return {'receiver_mbps': receiver['bits_per_second'] / 1e6,
            'received_bytes': receiver['bytes'], 'seconds': receiver['seconds'],
            'retransmits': sender.get('retransmits'),
            'lost_percent': receiver.get('lost_percent'), 'jitter_ms': receiver.get('jitter_ms')}

def tc_counters(lab, config):
    result = {}
    for direction, interface in [('peer_to_host', config['uplink']), ('host_to_peer', config['host_representor'])]:
        raw = lab.run(lab.guest('dpu', 'sudo', 'tc', '-s', '-j', 'filter', 'show', 'dev', interface, 'ingress')).stdout
        entries = json.loads(raw)
        selected = [e['options'] for e in entries if e.get('pref') == config['tc_preference'] and 'options' in e]
        if len(selected) != 1 or not selected[0].get('skip_hw') or not selected[0].get('not_in_hw'):
            raise ValueError(f'software baseline is not proven skip_hw/not_in_hw on {interface}: {raw}')
        actions = selected[0]['actions']
        result[direction] = {'packets': sum(a['stats']['packets'] for a in actions),
                             'bytes': sum(a['stats']['bytes'] for a in actions), 'filter': selected[0]}
    return result

def counters(lab, mode, config):
    if mode == 'software':
        return tc_counters(lab, config)
    output = lab.command('stats', 'MLX5_BENCH_STATS_DONE')
    return {name: {'packets': int(packets), 'bytes': int(size)} for name, packets, size in
            re.findall(r'COUNTER (\w+) packets=(\d+) bytes=(\d+)', output)}

def require_idle_server(lab):
    if lab.run(lab.guest('host', 'ss', '-H', '-ltn', 'sport = :5201')).stdout.strip():
        raise ValueError('iperf3 port 5201 is already listening on the host VM; stop the existing server before using the automated runner')

def run_case(lab, name, flags, args):
    require_idle_server(lab)
    server_log = lab.root / f'{name}-server.json'
    server = lab.spawn(lab.guest('host', 'timeout', str(args.duration + args.omit + 45),
                               'iperf3', '-s', '-1', '-B', '198.18.0.1', '-J', '--idle-timeout', '15'), server_log)
    deadline = time.monotonic() + 15
    while not lab.run(lab.guest('host', 'ss', '-H', '-ltn', 'sport = :5201')).stdout.strip():
        if server.poll() is not None or time.monotonic() >= deadline:
            raise RuntimeError('iperf3 server did not become ready: ' + server_log.read_text())
        time.sleep(.2)
    command = lab.guest('peer', 'iperf3', '-c', '198.18.0.1', '-B', '198.18.0.2',
                        '-t', str(args.duration), '-O', str(args.omit), '-J', '--connect-timeout', '5000',
                        '--get-server-output', *flags)
    client = subprocess.run(command, stdin=subprocess.DEVNULL, text=True, capture_output=True,
                            timeout=args.duration + args.omit + 30)
    (lab.root / f'{name}-client.json').write_text(client.stdout)
    (lab.root / f'{name}-client.stderr').write_text(client.stderr)
    if client.returncode:
        raise RuntimeError(f'iperf3 {name} failed ({client.returncode}): {client.stderr} {client.stdout}')
    if server.wait(timeout=20):
        raise RuntimeError('iperf3 server failed: ' + server_log.read_text())
    return metrics(json.loads(client.stdout))

def round_mode(mode, repeat, args):
    directory = Path(args.artifacts).resolve() / f'{repeat:02d}-{mode}'
    options = argparse.Namespace(prefix=args.prefix, artifacts=str(directory), vendor=False,
                                 binary='/usr/local/bin/mlx5-flow-bench')
    lab = verify.Lab(options)
    rows = []
    prepared = False
    try:
        require_idle_server(lab)
        prepare = ['sudo', 'mlx5-flow-prepare'] + (['--software'] if mode == 'software' else [])
        config = json.loads(lab.run(lab.guest('dpu', *prepare)).stdout.splitlines()[-1])
        prepared = True
        (directory / 'mode.json').write_text(json.dumps(config, indent=2) + '\n')
        if mode == 'doca':
            lab.app = lab.spawn(lab.guest('dpu', 'sudo', options.binary, '-l', '0-1', '--',
                                         '-r', config['representors'][0], '-r', config['representors'][1]), lab.log, interactive=True)
            lab.wait_text(lab.log, 'MLX5_BENCH_READY', lab.app)
        before = counters(lab, mode, config)
        cases = [('tcp-forward', ['-P', '1']), ('tcp-reverse', ['-P', '1', '-R']),
                 ('tcp-parallel', ['-P', '4']), ('udp-forward', ['-u', '-b', args.udp_rate, '-l', '1400'])]
        for name, flags in cases:
            row = {'mode': mode, 'repeat': repeat, 'test': name, **run_case(lab, name, flags, args)}
            rows.append(row)
            (directory / 'results.json').write_text(json.dumps(rows, indent=2) + '\n')
            print(f'{mode:8} repeat={repeat} {name:12} receiver={row["receiver_mbps"]:.2f} Mbit/s loss={row["lost_percent"]} retransmits={row["retransmits"]}', flush=True)
        after = counters(lab, mode, config)
        for direction in ('peer_to_host', 'host_to_peer'):
            if after[direction]['packets'] <= before[direction]['packets']:
                raise ValueError(f'{mode}: no forwarding-counter increase for {direction}: before={before}, after={after}')
        (directory / 'counters.json').write_text(json.dumps({'before': before, 'after': after}, indent=2) + '\n')
        if lab.app:
            lab.app.stdin.write('quit\n'); lab.app.stdin.flush()
            if lab.app.wait(timeout=25):
                raise RuntimeError(lab.log.read_text())
    finally:
        primary = sys.exc_info()[1]
        cleanups = [lab.close]
        if mode == 'software' and prepared:
            cleanups.append(lambda: lab.run(lab.guest('dpu', 'sudo', 'mlx5-flow-prepare')))
        failures = []
        for cleanup in cleanups:
            try:
                cleanup()
            except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                failures.append(error)
        if failures:
            for error in failures if primary else failures[1:]:
                print(f'warning: benchmark cleanup failed: {error}', file=sys.stderr)
            if primary is None:
                raise failures[0]
    return rows

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', default='mlx5-doca')
    parser.add_argument('--mode', choices=['both', 'software', 'doca'], default='both')
    parser.add_argument('--duration', type=int, default=30)
    parser.add_argument('--omit', type=int, default=3)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--udp-rate', default='100M')
    parser.add_argument('--artifacts', default=str(HERE / '.artifacts/benchmark'))
    args = parser.parse_args()
    if args.duration < 1 or args.omit < 0 or args.repeats < 1:
        parser.error('duration and repeats must be positive; omit must be nonnegative')
    if not re.fullmatch(r'[1-9][0-9]*[KMG]?', args.udp_rate):
        parser.error('udp-rate must be a positive bitrate, optionally followed by K, M or G')
    root = Path(args.artifacts).resolve(); root.mkdir(parents=True, exist_ok=True)
    metadata = {'configuration': vars(args), 'capture': 'Disable vis/tcpdump capture and other traffic before measurement.', 'endpoints': {}}
    for role in ('host', 'peer', 'dpu'):
        details = {}
        for name, command in [('kernel', ['uname', '-a']), ('cpu', ['lscpu']), ('addresses', ['ip', '-j', 'address'])]:
            details[name] = subprocess.check_output(['vm', 'shell', f'{args.prefix}-{role}', '--', *command], text=True, stdin=subprocess.DEVNULL)
        if role != 'dpu':
            details['iperf3'] = subprocess.check_output(['vm', 'shell', f'{args.prefix}-{role}', '--', 'iperf3', '--version'], text=True, stdin=subprocess.DEVNULL)
        metadata['endpoints'][role] = details
    (root / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    rows = []
    for repeat in range(1, args.repeats + 1):
        modes = (['software', 'doca'] if repeat % 2 else ['doca', 'software']) if args.mode == 'both' else [args.mode]
        for mode in modes:
            rows.extend(round_mode(mode, repeat, args))
            (root / 'results.json').write_text(json.dumps(rows, indent=2) + '\n')
            with (root / 'results.csv').open('w') as file:
                writer = csv.DictWriter(file, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    summary = []
    for mode, test in sorted({(row['mode'], row['test']) for row in rows}):
        values = [row['receiver_mbps'] for row in rows if row['mode'] == mode and row['test'] == test]
        summary.append({'mode': mode, 'test': test, 'median_mbps': statistics.median(values),
                        'min_mbps': min(values), 'max_mbps': max(values), 'samples': len(values)})
    (root / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))
    print('MLX5_BENCHMARK_COMPLETED', flush=True)

if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'Benchmark failed\n  problem: {error}', file=sys.stderr)
        sys.exit(1)
