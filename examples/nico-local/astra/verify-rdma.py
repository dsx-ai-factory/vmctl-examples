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
verifier=pathlib.Path(__file__).resolve().parents[3]/'deps/vmctl-library/devices/connectx9/tests/rdma/verify-transfer.py'
if not verifier.is_file():
 raise SystemExit('Initialize the pinned library dependency before running this probe')
subnets=[128,136,129,137,130,138,131,139];devices=[0,4,10,14,18,22,26,30]
def cmd(n,*args):return ['vm','shell',f'nico-local-dpf-host-{n}','--','sudo','-n',*args]
def run(n,*args,**kw):return subprocess.run(cmd(n,*args),check=True,timeout=90,**kw)
try:
 results=[]
 for b in ([options.rail] if options.rail is not None else range(8)):
  for size in (256,4097,65536):
   for source,dest in ((1,2),(2,1)):
    tag=f'b{b}-{source}to{dest}-{size}';print('START',tag,flush=True)
    for n in (1,2):run(n,'sh','-c','truncate -s0 /dev/shm/nico-rdma-test.bin; truncate -s8388608 /dev/shm/nico-rdma-test.bin; printf 0xa5a5a5a5 > /tmp/nico-rdma-pattern.txt')
    args=['timeout','45','/opt/nico-test-perftest/run','-d',f'mlx5_{devices[b]}','-x','1','-s',str(size),'-n','64','-t','8','-I','0','--mmap=/dev/shm/nico-rdma-test.bin']
    with (root/f'{tag}-server.log').open('w') as sl,(root/f'{tag}-client.log').open('w') as cl:
     server=subprocess.Popen(cmd(dest,*args,'--payload_file_path=/tmp/nico-rdma-pattern.txt'),stdout=sl,stderr=subprocess.STDOUT)
     try:
      time.sleep(2)
      client=subprocess.run(cmd(source,*args,f'10.{subnets[b]}.0.{212 if dest==1 else 214}'),stdout=cl,stderr=subprocess.STDOUT,timeout=65)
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
