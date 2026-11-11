#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import subprocess, pathlib, time, json, sys
import argparse
parser=argparse.ArgumentParser(description="Retained Nico ASTRA RDMA WRITE payload probe; run on the VM host.")
parser.add_argument('--output', type=pathlib.Path, required=True)
parser.add_argument('--rail', type=int, choices=range(8))
options=parser.parse_args()
root=options.output
root.mkdir(parents=True, exist_ok=False)
workspace=pathlib.Path(__file__).resolve().parents[3]
verifier=workspace/'devices/connectx9/tests/rdma/verify-transfer.py'
if not verifier.is_file():
 verifier=workspace/'deps/vmctl-library/devices/connectx9/tests/rdma/verify-transfer.py'
if not verifier.is_file():
 raise SystemExit('Initialize the pinned library dependency before running this probe')
from probe_addresses import rail_addresses
def cmd(n,*args):return ['vm','shell',f'nico-local-dpf-host-{n}','--','sudo','-n',*args]
def run(n,*args,**kw):return subprocess.run(cmd(n,*args),check=True,timeout=90,**kw)
discover='''import json
from pathlib import Path
mapping={}
for device in Path('/sys/class/infiniband').iterdir():
 try:
  interface=(device/'ports/1/gid_attrs/ndevs/1').read_text().strip()
  kind=(device/'ports/1/gid_attrs/types/1').read_text().strip()
 except OSError:
  continue
 if kind!='RoCE v2':continue
 mac=(Path('/sys/class/net')/interface/'address').read_text().strip().lower()
 mapping.setdefault(mac,[]).append(device.name)
print(json.dumps(mapping))
'''
devices={}
rails={}
for n in (1,2):
 rails[n]=rail_addresses(n,json.loads(run(n,'ip','-j','address',capture_output=True,text=True).stdout))
 (root/f'host{n}-addresses.json').write_text(json.dumps(rails[n],indent=2))
 mapping=json.loads(run(n,'python3','-c',discover,capture_output=True,text=True).stdout)
 devices[n]={}
 for b in ([options.rail] if options.rail is not None else range(8)):
  mac=f'02:60:{n:02x}:{b:02x}:00:10'
  matches=mapping.get(mac,[])
  if len(matches)!=1:raise RuntimeError(f'host {n} rail {b}: expected one RDMA device for {mac}, found {matches}')
  devices[n][b]=matches[0]
 (root/f'host{n}-rdma-devices.json').write_text(json.dumps(devices[n],indent=2))
try:
 results=[]
 for b in ([options.rail] if options.rail is not None else range(8)):
  for size in (256,4097,65536):
   for source,dest in ((1,2),(2,1)):
    tag=f'b{b}-{source}to{dest}-{size}';print('START',tag,flush=True)
    for n in (1,2):run(n,'sh','-c','truncate -s0 /dev/shm/nico-rdma-test.bin; truncate -s8388608 /dev/shm/nico-rdma-test.bin; printf 0xa5a5a5a5 > /tmp/nico-rdma-pattern.txt')
    def args(n):return ['timeout','45','/opt/nico-test-perftest/run','-d',devices[n][b],'-x','1','-s',str(size),'-n','64','-t','8','-I','0','--mmap=/dev/shm/nico-rdma-test.bin']
    with (root/f'{tag}-server.log').open('w') as sl,(root/f'{tag}-client.log').open('w') as cl:
     server=subprocess.Popen(cmd(dest,*args(dest),'--payload_file_path=/tmp/nico-rdma-pattern.txt'),stdout=sl,stderr=subprocess.STDOUT)
     try:
      time.sleep(2)
      client=subprocess.run(cmd(source,*args(source),rails[dest][b]['address']),stdout=cl,stderr=subprocess.STDOUT,timeout=65)
      src=server.wait(timeout=65)
     finally:
      if server.poll() is None:
       try:server.wait(timeout=65)
       except subprocess.TimeoutExpired:
        server.kill();server.wait()
    if src or client.returncode:
     print('FAIL',tag,'server',src,'client',client.returncode,flush=True)
     print((root/f'{tag}-server.log').read_text(),(root/f'{tag}-client.log').read_text(),flush=True)
     sys.exit(1)
    for n,label in ((source,'source'),(dest,'received')):
     with (root/f'{tag}-{label}.bin').open('wb') as f:run(n,'cat','/dev/shm/nico-rdma-test.bin',stdout=f)
    subprocess.run([sys.executable,str(verifier),str(root/f'{tag}-server.log'),str(root/f'{tag}-received.bin'),str(size),str(root/f'{tag}-source.bin')],check=True)
    results.append(tag);(root/'passed.json').write_text(json.dumps(results));print('PASS',tag,flush=True)
 print('PASS total',len(results),'buffer comparisons;',len(results)*64,'RDMA WRITEs',flush=True)
finally:
 for n in (1,2):
  try:run(n,'rm','-f','/dev/shm/nico-rdma-test.bin','/tmp/nico-rdma-pattern.txt')
  except Exception as error:print(f'cleanup host {n}: {error}',file=sys.stderr)
