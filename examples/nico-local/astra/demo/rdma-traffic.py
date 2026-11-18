#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Display and execute the stock perftest commands used by the viz recording."""
import argparse
import hashlib
from ipaddress import IPv4Address, IPv6Address
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

ROOT = Path('/tmp/nico-rdma-traffic')

def digest(data):
    return hashlib.sha256(data).hexdigest()

def select(host):
    rows=json.loads(subprocess.check_output(['ip','-j','address'],text=True))
    mac=f'02:60:{host:02x}:00:00:10'
    rows=[x for x in rows if x.get('address')==mac]
    if len(rows)!=1:
        raise RuntimeError('expected one rail 0 interface')
    addresses=[x['local'] for x in rows[0].get('addr_info',[]) if x.get('family')=='inet' and x.get('scope')=='global']
    if len(addresses)!=1:
        raise RuntimeError('expected one rail 0 IPv4 address')
    found=[]
    for dev in Path('/sys/class/infiniband').iterdir():
        port=dev/'ports/1'
        for f in (port/'gids').iterdir():
            try:
                interface=(port/'gid_attrs/ndevs'/f.name).read_text().strip()
                kind=(port/'gid_attrs/types'/f.name).read_text().strip()
                gid=IPv6Address(f.read_text().strip())
            except (OSError,ValueError):
                continue
            if interface==rows[0]['ifname'] and kind=='RoCE v2' and gid.ipv4_mapped==IPv4Address(addresses[0]):
                found.append((dev.name,int(f.name)))
    if len(found)!=1:
        raise RuntimeError(f'expected one IPv4 RoCE v2 GID, found {found}')
    return {'interface':rows[0]['ifname'],'address':addresses[0],'device':found[0][0],'gid_index':found[0][1]}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('info','prepare','server','client','result','_serve'))
    parser.add_argument('--host',type=int,choices=(1,2),required=True)
    parser.add_argument('--phase',choices=('same','cross','restored','qualify'),default='same')
    parser.add_argument('--seconds',type=int,default=0)
    parser.add_argument('--destination',default='10.128.0.214')
    args=parser.parse_args()
    ROOT.mkdir(exist_ok=True)
    phase=args.phase
    if not 0 <= args.seconds <= 60:
        raise RuntimeError('duration must be between 0 and 60 seconds')
    seconds = args.seconds if phase != 'cross' else 0
    server_timeout = seconds + 45
    client_timeout = seconds + 20 if seconds else 12
    data=ROOT/f'{phase}.json'
    buffer=Path(f'/dev/shm/nico-rdma-traffic-{phase}.bin')
    pattern=ROOT/f'{phase}.pattern'
    log=ROOT/f'{phase}.log'
    status=ROOT/f'{phase}.exit'
    selected=select(args.host)
    if args.action=='info':
        print(json.dumps(selected,indent=2),flush=True)
        return
    if args.action=='prepare':
        for p in (status,log):
            p.unlink(missing_ok=True)
        with buffer.open('wb') as stream:
            stream.truncate(8388608)
        pattern.write_text('0x12345678' if args.host==1 else '0xa5a5a5a5')
        data.write_text(json.dumps({'before_sha256':digest(buffer.read_bytes()),'endpoint':selected}))
        print(f'Prepared host {args.host} buffer: {buffer}',flush=True)
        return
    command=['/opt/nico-test-perftest/run','-d',selected['device'],'-x',str(selected['gid_index']),
             '-s','65536','-n','64','-t','8','-I','0',f'--mmap={buffer}',f'--payload_file_path={pattern}']
    if seconds:
        pos=command.index('-n')
        command[pos:pos+2]=['-D',str(seconds)]
    if args.action=='_serve':
        with log.open('w') as stream:
            result=subprocess.run(['timeout',str(server_timeout),'stdbuf','-oL','-eL',*command],stdout=stream,stderr=subprocess.STDOUT,timeout=server_timeout+5)
        status.write_text(str(result.returncode))
        return
    if args.action=='server':
        if args.host!=2:
            raise RuntimeError('host 2 must be the server')
        print('$',shlex.join(['timeout',str(server_timeout),*command]),flush=True)
        with (ROOT/f'{phase}.worker.log').open('w') as worker_log:
            subprocess.Popen([sys.executable,__file__,'_serve','--host','2','--phase',phase,'--seconds',str(seconds)],
                             stdin=subprocess.DEVNULL,stdout=worker_log,stderr=subprocess.STDOUT,start_new_session=True)
        deadline=time.monotonic()+8
        while True:
            listener=subprocess.check_output(['ss','-ltnp','sport = :18515'],text=True)
            if re.search(r'\("(?:ib_write_bw|run)",pid=',listener):
                break
            if time.monotonic()>deadline or status.exists():
                detail=(ROOT/f'{phase}.worker.log').read_text()+'\n'+(log.read_text() if log.exists() else '')
                raise RuntimeError('perftest listener did not start: '+detail)
            time.sleep(.25)
        print(listener,flush=True)
        return
    if args.action=='client':
        if args.host!=1:
            raise RuntimeError('host 1 must be the client')
        command+= [args.destination]
        print('$',shlex.join(['timeout',str(client_timeout),*command]),flush=True)
        result=subprocess.run(['timeout',str(client_timeout),'stdbuf','-oL','-eL',*command],timeout=client_timeout+6)
        if phase=='cross':
            if result.returncode!=124:
                raise RuntimeError(f'expected connection timeout, got {result.returncode}')
            print('PASS: cross-S-VPC connection timed out before RDMA setup',flush=True)
        else:
            if result.returncode:
                raise RuntimeError(f'RDMA client failed: {result.returncode}')
            source_hash=digest(buffer.read_bytes()[:65536])
            if source_hash in (digest(bytes(65536)), digest(bytes([0xa5])*65536)):
                raise RuntimeError('source contains no distinct client payload')
            print('source_sha256='+source_hash,flush=True)
            print('PASS: RDMA WRITE client completed',flush=True)
        return
    deadline=time.monotonic()+55
    while not status.exists() and time.monotonic()<deadline:
        time.sleep(.5)
    if not status.exists():
        raise RuntimeError('server did not finish')
    code=int(status.read_text())
    print(log.read_text(),flush=True)
    content=buffer.read_bytes()
    if phase=='cross':
        before=json.loads(data.read_text())['before_sha256']
        after=digest(content)
        if code!=124 or before!=after:
            raise RuntimeError('negative transfer changed the destination or server did not time out')
        print('destination_before_sha256='+before,flush=True)
        print('destination_after_sha256='+after,flush=True)
        print('PASS: destination unchanged; TCP control connection blocked',flush=True)
    else:
        if code:
            raise RuntimeError(f'RDMA server failed: {code}')
        text=log.read_text()
        base=re.search(r'allocated mmap buffer of size (\d+) at (0x[0-9a-f]+)',text)
        address=re.search(r'local address:.*?VAddr (0x[0-9a-fA-F]+)',text)
        if not base or not address or int(address[1],16)-int(base[2],16)!=65536:
            raise RuntimeError('unexpected destination mmap layout')
        received_hash=digest(content[65536:131072])
        print('destination_sha256='+received_hash,flush=True)
        if content[:65536]==content[65536:131072] or received_hash==digest(bytes(65536)):
            raise RuntimeError('RDMA destination contains no distinct transferred payload')
        print('Destination contains 65,536 transferred bytes; compare destination_sha256 to source_sha256',flush=True)

if __name__=='__main__':
    main()
