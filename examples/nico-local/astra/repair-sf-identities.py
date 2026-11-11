#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Repair duplicate factory SF identities after DPF initialization in this ASTRA lab.

DPF's SF GUID setup can retain temporary eth names across auxiliary rebinds.
This recovery changes only duplicated factory addresses, after proving the
auxiliary-device identity, including when CNI has moved it into a namespace.
Run after SF initialization, before tenant qualification. No vendor binary is
modified; this is a provisioning workaround, not a device-model fix.
"""
import collections
import json
from pathlib import Path
import subprocess
import time


def run(*args):
    return subprocess.check_output(args, text=True)


def expected_mac(port, old):
    pf, sf = port['pfnum'], port['sfnum']
    if port['device'] != f'0000:03:00.{pf}' or pf not in (0, 1) or not 0 <= sf < 63:
        raise ValueError('Unexpected ASTRA SF identity')
    parts = old.split(':')
    if len(parts) != 6 or parts[:3] != ['02', '00', '00'] or parts[3] not in ('01', '02') or parts[4] != '80':
        raise ValueError('Not an ASTRA factory SF MAC')
    base = int(f'020000{parts[3]}8082', 16)
    return ':'.join(f'{byte:02x}' for byte in (base + pf * 0x40 + sf).to_bytes(6, 'big'))


def main():
    ports=json.loads(run('mlnx-sf','-a','show','-j'))
    macs=collections.Counter(v['function']['hw_addr'] for v in ports.values())
    changes=[]
    for key,v in ports.items():
     old=v['function']['hw_addr'];pf=v['pfnum'];sf=v['sfnum']
     if macs[old]<2:continue
     expected=expected_mac(v,old)
     if old==expected:continue
     assert macs[expected]==0,(key,expected)
     net=v['sf_netdev'];prefix=[]
     if net:
      assert net==f'enP0p3s0f{pf}S{sf}',(key,net)
      assert Path('/sys/class/net',net,'address').read_text().strip()==old
     else:
      matches=[]
      for row in json.loads(run('ip','-j','netns','list')):
       ns=row['name']
       for link in json.loads(run('ip','-j','-n',ns,'link')):
        if link.get('address')!=old:continue
        detail=run('ip','netns','exec',ns,'ethtool','-i',link['ifname'])
        if f"bus-info: {v['aux_dev']}\n" in detail:matches.append((ns,link['ifname']))
      assert len(matches)==1,(key,matches)
      ns,net=matches[0];prefix=['ip','netns','exec',ns]
     changes.append((key,net,old,expected,prefix))
    if changes:
     backup=Path('/var/lib/vmctl-lab');backup.mkdir(exist_ok=True)
     (backup/f'sf-identities-before-{time.time_ns()}.json').write_text(json.dumps(ports,indent=2))
     for key,net,old,new,prefix in changes:
      subprocess.run(prefix+['ip','link','set','dev',net,'address',new],check=True)
      subprocess.run(['/opt/mellanox/iproute2/sbin/mlxdevm','port','function','set',key,'hw_addr',new],check=True)
      actual=json.loads(run('devlink','-j','port','show',key))['port'][key]['function']['hw_addr']
      assert actual==new and json.loads(run(*(prefix+['ip','-j','link','show','dev',net])))[0]['address']==new
      print(key,old,'->',new,flush=True)
    allports=json.loads(run('devlink','-j','port','show'))['port']
    addresses=[v['function']['hw_addr'] for v in allports.values() if 'hw_addr' in v.get('function',{})]
    assert len(addresses)==len(set(addresses)),'duplicate devlink MAC remains'
    print('unique devlink MAC identities verified',flush=True)


if __name__ == '__main__':
    main()
