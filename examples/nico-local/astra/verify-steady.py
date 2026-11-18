#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import os
import concurrent.futures,subprocess,shlex,json
from probe_addresses import rail_addresses
rails={}
for n in (1,2):
 command=['vm','shell',f'nico-local-dpf-host-{n}','--','ip','-j','address']
 rows=json.loads(subprocess.check_output(['ssh',os.environ.get('NICO_ASTRA_VM_HOST','spark4'),shlex.join(command)],text=True,timeout=40))
 rails[n]=rail_addresses(n,rows)
def test(n):
 script='''import subprocess,json
n=NODE
rails=json.loads(RAILS)
for b in range(8):
 iface=rails[str(n)][str(b)]['interface']; peer=rails[str(3-n)][str(b)]['address']
 out=subprocess.check_output(['ping','-I',iface,'-M','do','-s','1472','-c','3','-w','8',peer],text=True)
 assert '3 packets transmitted, 3 received, 0% packet loss' in out,out
 print(f'PASS host{n} board{b}: 3/3 full-MTU packets',flush=True)
'''.replace('NODE',str(n)).replace('RAILS',repr(json.dumps(rails)))
 return subprocess.check_output(['ssh',os.environ.get('NICO_ASTRA_VM_HOST','spark4'),shlex.join(['vm','shell',f'nico-local-dpf-host-{n}','--','python3','-c',script])],text=True,timeout=120)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 for out in pool.map(test,(1,2)):print(out,flush=True)
print('PASS all sixteen directions: 48/48 full-MTU packets after convergence')
