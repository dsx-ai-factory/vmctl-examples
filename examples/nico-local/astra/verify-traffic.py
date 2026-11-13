#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import os
"""Runtime functional checks for Nico-created PF attachments; no forwarding rules."""
import json, subprocess, shlex, sys, time
from pathlib import Path
root=Path(__file__).parent

def guest(n,*args,timeout=40):
 command=['vm','shell',f'nico-local-dpf-host-{n}','--',*args]
 return subprocess.check_output(['ssh',os.environ.get('NICO_ASTRA_VM_HOST','spark4'),shlex.join(command)],text=True,timeout=timeout)

from probe_addresses import rail_addresses
rails={}
for n in (1,2):
 deadline=time.monotonic()+300
 while True:
  try:
   rails[n]=rail_addresses(n,json.loads(guest(n,'ip','-j','address')))
   break
  except ValueError as error:
   if time.monotonic()>deadline:raise
   print(str(error),flush=True);time.sleep(10)
 print(f'host {n}: all eight rail addresses discovered: {rails[n]}',flush=True)

unit='nico-astra-traffic-test'
started=[]
try:
 for n in (1,2):
  server='''from http.server import BaseHTTPRequestHandler,HTTPServer
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):
  body=b"nico-astra-host-%d"
  self.send_response(200);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
HTTPServer(("0.0.0.0",18081),Handler).serve_forever()
'''%n
  guest(n,'sudo','-n','systemd-run','--quiet','--collect','--unit='+unit,'python3','-u','-c',server)
  started.append(n)
 # systemd-run returns before Python has opened the listener (including DNS).
 for n in (1,2):
  ready_script = """import time, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
deadline = time.monotonic() + 90
while True:
 try:
  with opener.open('http://127.0.0.1:18081/', timeout=2) as response:
   assert response.read() == b'nico-astra-host-NODE'
  break
 except OSError:
  if time.monotonic() >= deadline: raise
  time.sleep(1)
""".replace('NODE', str(n))
  guest(n, 'python3', '-c', ready_script, timeout=100)
 for n in (1,2):
  peer=3-n
  for b in range(8):
   iface=rails[n][b]['interface'];dest=rails[peer][b]['address']
   print(guest(n,'ping','-I',iface,'-M','do','-s','1472','-c','3','-w','10',dest),flush=True)
   result=guest(n,'curl','--fail','--silent','--show-error','--noproxy','*','--interface',iface,'--max-time','10',f'http://{dest}:18081/')
   assert result==f'nico-astra-host-{peer}',(n,b,result)
   print(f'PASS host{n} board{b} {iface} -> {dest}: 1500-byte ICMP and HTTP',flush=True)
 print('PASS: bidirectional ICMP and HTTP on all eight Nico-created Weave PF pairs. RDMA, isolation and performance NOT TESTED.',flush=True)
finally:
 for n in started:
  try:guest(n,'sudo','-n','systemctl','stop',unit+'.service',timeout=15)
  except Exception as e:print(f'cleanup host {n}: {e}',file=sys.stderr)
