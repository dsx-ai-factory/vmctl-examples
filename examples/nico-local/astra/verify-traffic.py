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

subnets=[128,136,129,137,130,138,131,139]
expected={n:{f'02:60:{n:02x}:{b:02x}:00:10':f'10.{s}.0.{212 if n==1 else 214}' for b,s in enumerate(subnets)} for n in (1,2)}
interfaces={}
for n in (1,2):
 # Observe the tenant image's existing DHCP configuration.
 deadline=time.monotonic()+300
 while True:
  rows=json.loads(guest(n,'ip','-j','address'))
  interfaces[n]={r.get('address'):r['ifname'] for r in rows}
  configured={r.get('address'):{a['local'] for a in r.get('addr_info',[])} for r in rows}
  missing=[m for m,ip in expected[n].items() if ip not in configured.get(m,set())]
  if not missing:break
  if time.monotonic()>deadline:raise RuntimeError(f'host {n} missing Weave DHCP addresses on {missing}')
  print(f'host {n}: waiting for DHCP on {len(missing)} CX9 PFs',flush=True);time.sleep(10)
 print(f'host {n}: all eight DHCP addresses match Weave',flush=True)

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
 for n in (1,2):
  peer=3-n
  for b in range(8):
   mac=f'02:60:{n:02x}:{b:02x}:00:10'; peer_mac=f'02:60:{peer:02x}:{b:02x}:00:10'
   iface=interfaces[n][mac];dest=expected[peer][peer_mac]
   print(guest(n,'ping','-I',iface,'-M','do','-s','1472','-c','3','-w','10',dest),flush=True)
   result=guest(n,'curl','--fail','--silent','--show-error','--noproxy','*','--interface',iface,'--max-time','10',f'http://{dest}:18081/')
   assert result==f'nico-astra-host-{peer}',(n,b,result)
   print(f'PASS host{n} board{b} {iface} -> {dest}: 1500-byte ICMP and HTTP',flush=True)
 print('PASS: bidirectional ICMP and HTTP on all eight Nico-created Weave PF pairs. RDMA, isolation and performance NOT TESTED.',flush=True)
finally:
 for n in started:
  try:guest(n,'sudo','-n','systemctl','stop',unit+'.service',timeout=15)
  except Exception as e:print(f'cleanup host {n}: {e}',file=sys.stderr)
