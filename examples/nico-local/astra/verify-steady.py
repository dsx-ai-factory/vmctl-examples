#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import os
import concurrent.futures,subprocess,shlex,json
subnets=[128,136,129,137,130,138,131,139]
def test(n):
 script='''import subprocess,json
n=NODE
rows=json.loads(subprocess.check_output(['ip','-j','address']))
ifs={r.get('address'):r['ifname'] for r in rows}
for b,s in enumerate([128,136,129,137,130,138,131,139]):
 iface=ifs[f'02:60:{n:02x}:{b:02x}:00:10']; peer=f'10.{s}.0.{214 if n==1 else 212}'
 out=subprocess.check_output(['ping','-I',iface,'-M','do','-s','1472','-c','3','-w','8',peer],text=True)
 assert '3 packets transmitted, 3 received, 0% packet loss' in out,out
 print(f'PASS host{n} board{b}: 3/3 full-MTU packets',flush=True)
'''.replace('NODE',str(n))
 return subprocess.check_output(['ssh',os.environ.get('NICO_ASTRA_VM_HOST','spark4'),shlex.join(['vm','shell',f'nico-local-dpf-host-{n}','--','python3','-c',script])],text=True,timeout=120)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 for out in pool.map(test,(1,2)):print(out,flush=True)
print('PASS all sixteen directions: 48/48 full-MTU packets after convergence')
