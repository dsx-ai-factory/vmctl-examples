#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Bounded stock perftest pairs, imported by run.py."""
import argparse
from datetime import datetime, timezone
import importlib.util
import json
import math
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


class Interrupted(KeyboardInterrupt):
    pass


def interrupt(signum, _frame):
    # A second signal must not interrupt ownership cleanup.
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, signal.SIG_IGN)
    raise Interrupted(f'Interrupted by signal {signum}')


def save(run):
    temporary = run.output / 'report.json.tmp'
    temporary.write_text(json.dumps(run.report, indent=2) + '\n')
    temporary.replace(run.output / 'report.json')


def matrix(machines, expanded=False):
    cases = []
    for connection, tools, sizes in (
        ('RC', ('ib_send_bw', 'ib_read_bw', 'ib_write_bw',
                'ib_send_lat', 'ib_read_lat', 'ib_write_lat'), (64, 4097)),
        ('UD', ('ib_send_lat',), (64, 1024)),
    ):
        for tool in tools:
            for size in sizes:
                for server, client in (machines, tuple(reversed(machines))):
                    index = len(cases) + 1
                    cases.append(dict(index=index, tool=tool, connection=connection,
                                      size=size, iterations=1000, server=server,
                                      client=client, port=19000 + index,
                                      name=f'{index:02d}-{tool}-{connection}-{size}-{server[-1]}-{client[-1]}'))
    if expanded:
        for tool in ('ib_send_bw', 'ib_write_bw', 'ib_send_lat', 'ib_write_lat'):
            for size in (64, 4097):
                for server, client in (machines, tuple(reversed(machines))):
                    index = len(cases) + 1
                    cases.append(dict(index=index, tool=tool, connection='UC', size=size,
                                      iterations=1000, server=server, client=client,
                                      port=19000 + index,
                                      name=f'{index:02d}-{tool}-UC-{size}-{server[-1]}-{client[-1]}'))
        for tool in ('ib_atomic_bw', 'ib_atomic_lat'):
            for operation in ('CMP_AND_SWAP', 'FETCH_AND_ADD'):
                for server, client in (machines, tuple(reversed(machines))):
                    index = len(cases) + 1
                    cases.append(dict(index=index, tool=tool, connection='RC', size=8,
                                      iterations=1000, atomic_operation=operation,
                                      server=server, client=client, port=19000 + index,
                                      name=f'{index:02d}-{tool}-{operation}-{server[-1]}-{client[-1]}'))
    return cases


def arguments(case, device):
    args = [case['tool'], '-d', device, '-i', '1', '-c', case['connection'],
            '-m', '1024', '-n', str(case['iterations']), '-s', str(case['size']),
            '-p', str(case['port']), '-F']
    if case['tool'].endswith('_bw'):
        args += ['-t', str(case.get('tx_depth', 16)), '-Q', '1', '-q', '1', '-N']
    else:
        args += ['-t', '1', '-Q', '1']
    if 'read' in case['tool'] or 'atomic' in case['tool']:
        args += ['-r', '1', '-o', str(case.get('outstanding', 1))]
    else:
        args += ['-r', str(case.get('rx_depth', 16 if 'send' in case['tool'] else 1)), '-I', '0']
    if 'atomic_operation' in case:
        args += ['-A', case['atomic_operation']]
    return args


def queue_stress_matrix(machines):
    cases = []
    for connection, tool, atomic in (
        ('RC', 'ib_send_bw', None), ('RC', 'ib_write_bw', None), ('RC', 'ib_read_bw', None),
        ('RC', 'ib_atomic_bw', 'CMP_AND_SWAP'), ('RC', 'ib_atomic_bw', 'FETCH_AND_ADD'),
        ('UC', 'ib_send_bw', None), ('UC', 'ib_write_bw', None),
    ):
        for server, client in (machines, tuple(reversed(machines))):
            index = len(cases) + 1
            case = dict(index=index, tool=tool, connection=connection, size=8 if atomic else 64,
                        iterations=4096, tx_depth=1024, server=server, client=client, port=19200 + index,
                        name=f'stress-{index:02d}-{tool}-{connection}-{atomic or "data"}-{server[-1]}-{client[-1]}')
            if 'send' in tool:
                case['rx_depth'] = 1024
            if 'read' in tool or atomic:
                case['outstanding'] = 16
            if atomic:
                case['atomic_operation'] = atomic
            cases.append(case)
    return cases


def check_configuration(output, case, role):
    """Reject silently clamped queue-stress settings on either endpoint."""
    expected = {'CQ Moderation': 1}
    if role == 'client':
        expected['TX depth'] = case['tx_depth']
    if role == 'server' and 'rx_depth' in case:
        expected['RX depth'] = case['rx_depth']
    if 'outstanding' in case:
        expected['Outstand reads'] = case['outstanding']
    for label, value in expected.items():
        found = re.findall(r'\b' + r'\s+'.join(label.split()) + r'\s*:\s*(\d+)\b', output)
        if found != [str(value)]:
            raise RuntimeError(f'{role} reported {label}={found}, expected exactly {value}')
    return expected


def check_result(output, case):
    rows = []
    for line in output.splitlines():
        match = re.fullmatch(r'\s*(\d+)\s+(\d+)\s+(.+?)\s*', line)
        if not match:
            continue
        try:
            values = [float(value) for value in match[3].split()]
        except ValueError:
            continue
        rows.append((int(match[1]), int(match[2]), values))
    expected_values = 3 if case['tool'].endswith('_bw') else 7
    if (len(rows) != 1 or rows[0][:2] != (case['size'], case['iterations'])
            or len(rows[0][2]) != expected_values
            or not all(math.isfinite(value) and value >= 0 for value in rows[0][2])):
        raise RuntimeError(f'Unexpected perftest result rows: {rows!r}')
    if not re.search(r'Link type\s*:\s*IB\b', output):
        raise RuntimeError('Perftest did not report the InfiniBand link layer')
    if not re.search(r'Connection type\s*:\s*' + case['connection'] + r'\b', output):
        raise RuntimeError('Perftest did not report the requested connection type')
    return dict(bytes=rows[0][0], iterations=rows[0][1], measurements=rows[0][2])


def stop_unit(run, machine, unit, label):
    # Only this pair's transient unit is addressed. RuntimeMaxSec is also a
    # guest-side backstop if the SSH connection disappears.
    script = ('load=$(systemctl show --property=LoadState --value "$1"); '
              'if [ "$load" != not-found ]; then '
              'timeout --kill-after=3s 10s systemctl stop "$1" || true; fi; '
              'load=$(systemctl show --property=LoadState --value "$1"); '
              'state=$(systemctl show --property=ActiveState --value "$1"); '
              'pid=$(systemctl show --property=MainPID --value "$1"); '
              '[ "$pid" = 0 ]; '
              '[ "$load" = not-found ] || [ "$state" = inactive ] || [ "$state" = failed ]; '
              'printf "UNIT_CLEANED unit=%s state=%s pid=%s\\n" "$1" "$state" "$pid"')
    for attempt in range(2):
        try:
            text = run.shell(machine, label + ('-stop' if attempt == 0 else '-stop-retry'),
                             'sudo', 'timeout', '--kill-after=3s', '25s', 'sh', '-ceu', script,
                             'perftest-unit-cleanup', unit, timeout=40)
            if f'UNIT_CLEANED unit={unit} ' not in text or 'pid=0' not in text:
                raise RuntimeError('Missing exact-unit cleanup confirmation')
            return
        except Exception:
            # Retry the same owned unit once. A successful retry must establish
            # the final inactive/no-process state; it never erases the first log.
            if attempt == 1:
                raise


def pair(run, case, devices):
    processes, streams = {}, []
    units = {role: f'ib-upstream-pf-{case["index"]:02d}-{role}.service'
             for role in ('server', 'client')}
    record = dict(case, status='running', endpoints={}, started=datetime.now(timezone.utc).isoformat())
    run.report['cases'].append(record)
    save(run)

    def start(role):
        machine = case[role]
        command = arguments(case, devices[machine]['device'])
        if role == 'client':
            command.append('198.18.49.1' if case['server'].endswith('-a') else '198.18.49.2')
        argv = [run.vm, 'shell', machine, '--', 'sudo', 'systemd-run', '--quiet',
                '--wait', '--pipe', '--collect', '--unit=' + units[role],
                '--property=RuntimeMaxSec=70s', 'timeout', '--signal=TERM',
                '--kill-after=5s', '60s', *command]
        log = run.output / (case['name'] + '-' + role + '.log')
        endpoint = dict(name=case['name'] + '-' + role, machine=machine, argv=argv,
                        tool_argv=command, log=log.name, guest_timeout_seconds=60,
                        unit_runtime_limit_seconds=70, unit=units[role], status='running')
        run.report['commands'].append(endpoint)
        record['endpoints'][role] = endpoint
        stream = log.open('xb')
        streams.append(stream)
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stream,
                                   stderr=subprocess.STDOUT)
        processes[role] = process
        return process, log

    try:
        server, server_log = start('server')
        run.wait_listener(case['name'], case['server'], case['port'], server, server_log)
        client, client_log = start('client')
        deadline = time.monotonic() + 80
        for role in ('client', 'server'):
            process = processes[role]
            process.wait(timeout=max(0.1, deadline - time.monotonic()))
            record['endpoints'][role]['exit_code'] = process.returncode
        failures = {role: process.returncode for role, process in processes.items() if process.returncode != 0}
        if failures:
            record['status'] = 'timed_out' if any(code in (124, 137) for code in failures.values()) else 'failed'
            raise RuntimeError(f'Perftest endpoint failure: {failures}')
        record['client_result'] = check_result(client_log.read_text(errors='replace'), case)
        if 'tx_depth' in case:
            record['queue_configuration'] = {
                role: check_configuration(log.read_text(errors='replace'), case, role)
                for role, log in (('client', client_log), ('server', server_log))}
        record['status'] = 'passed'
    except subprocess.TimeoutExpired as error:
        record.update(status='timed_out', error=str(error))
    except Exception as error:
        record.update(status='failed' if record['status'] == 'running' else record['status'], error=str(error))
    except KeyboardInterrupt as error:
        record.update(status='interrupted', error=str(error))
        raise
    finally:
        errors = []
        for role in processes:
            try:
                stop_unit(run, case[role], units[role], case['name'] + '-' + role)
            except Exception as error:
                errors.append(str(error))
        for role, process in processes.items():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            endpoint = record['endpoints'][role]
            endpoint['exit_code'] = process.returncode
            endpoint['status'] = 'passed' if process.returncode == 0 else ('timed_out' if process.returncode in (124, 137) else 'failed')
        for stream in streams:
            stream.close()
        record['finished'] = datetime.now(timezone.utc).isoformat()
        if record['status'] == 'failed' and any(endpoint.get('exit_code') in (124, 137)
                                                for endpoint in record['endpoints'].values()):
            record['status'] = 'timed_out'
        if errors:
            record['cleanup_errors'] = errors
            record['status'] = 'failed'
        save(run)
        if errors:
            raise RuntimeError(f'Cannot confirm perftest process cleanup: {errors}')


IDENTITY_SCRIPT = r'''
import hashlib,json,re,shutil,subprocess
from pathlib import Path
tools={}
for name in ('ib_send_bw','ib_read_bw','ib_write_bw','ib_send_lat','ib_read_lat','ib_write_lat','ib_atomic_bw','ib_atomic_lat'):
    path=shutil.which(name)
    if not path: raise RuntimeError('Missing upstream tool: '+name)
    version=subprocess.run([path,'-V'],capture_output=True,text=True,timeout=10)
    text=version.stdout+version.stderr
    if not re.search(r'Version:',text): raise RuntimeError('Missing version output: '+name)
    tools[name]=dict(path=path,sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),version=text,version_exit=version.returncode)
packages=subprocess.check_output(['dpkg-query','-W','-f=${binary:Package}\t${Version}\n','perftest','rdma-core','ibverbs-providers','libibverbs1','opensm'],text=True,timeout=10)
print(json.dumps(dict(tools=tools,packages=packages,kernel=subprocess.check_output(['uname','-r'],text=True).strip())))
'''

