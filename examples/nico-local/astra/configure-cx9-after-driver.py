#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Configure ASTRA CX9 multiport after openibd and before OVS; leave BF4 alone."""
import argparse,json,subprocess
from pathlib import Path

def run(*args):return subprocess.check_output(args,text=True)
def params(device,name):
 data=json.loads(run('devlink','-j','dev','param','show',device,'name',name))
 return data['param'][device][0]['values']
def apply():
 addresses=json.loads(Path('/etc/vmctl-lab/cx9-addresses.json').read_text())
 if len(addresses)!=32 or len(set(addresses))!=32:raise ValueError('expected 32 distinct CX9 functions')
 for address in addresses:
  if address in ('0000:03:00.0','0000:03:00.1'):raise ValueError('refuse to configure BF4 steering')
  p=Path('/sys/bus/pci/devices')/address
  if (p/'vendor').read_text().strip()!='0x15b3':raise ValueError(address+': unexpected PCI vendor')
  if (p/'driver').resolve().name!='mlx5_core':raise ValueError(address+': mlx5_core is not bound')
 run('modprobe','--ignore-install','mlx5_ib')
 for address in addresses:
  device='pci/'+address
  mode=next(v['value'] for v in params(device,'flow_steering_mode') if v['cmode']=='runtime')
  eswitch=run('devlink','dev','eswitch','show',device)
  if mode!='hmfs':
   if 'mode legacy' not in eswitch:raise RuntimeError(address+': HMFS required; preserve active offloads instead of changing steering')
   run('devlink','dev','param','set',device,'name','flow_steering_mode','value','hmfs','cmode','runtime')
  if 'mode switchdev' not in eswitch:run('devlink','dev','eswitch','set',device,'mode','switchdev')
 for address in addresses:
  device='pci/'+address
  if not any(v['cmode']=='runtime' and v['value'] is True for v in params(device,'esw_multiport')):
   run('devlink','dev','param','set',device,'name','esw_multiport','value','true','cmode','runtime')
  if not any(v['cmode']=='runtime' and v['value'] is True for v in params(device,'esw_multiport')):raise RuntimeError(address+': multiport readback failed')
  print('CX9 multiport verified',address,flush=True)
 print('All 32 CX9 functions verified; BF4 steering unchanged',flush=True)

def install(addresses):
 if len(addresses)!=32 or len(set(addresses))!=32:raise ValueError('expected 32 distinct CX9 functions')
 if {'0000:03:00.0','0000:03:00.1'}&set(addresses):raise ValueError('refuse BF4 configuration')
 directory=Path('/etc/vmctl-lab');directory.mkdir(exist_ok=True)
 config=directory/'cx9-addresses.json'
 if config.exists() and json.loads(config.read_text())!=addresses:raise ValueError('preserve existing device selection')
 config.write_text(json.dumps(addresses)+'\n')
 target=Path('/usr/local/libexec/vmctl-lab-cx9-multiport.py');target.parent.mkdir(parents=True,exist_ok=True)
 if target.exists() and target.read_bytes()!=Path(__file__).read_bytes():raise RuntimeError('preserve existing CX9 helper for review')
 target.write_bytes(Path(__file__).read_bytes());target.chmod(0o755)
 unit=Path('/etc/systemd/system/vmctl-lab-cx9-multiport.service')
 content='''[Unit]
Description=Configure ASTRA CX9 multiport after the vendor driver
DefaultDependencies=no
Requires=openibd.service
After=local-fs.target systemd-udev-settle.service openibd.service
Before=ovs-vswitchd.service dpu-agent.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /usr/local/libexec/vmctl-lab-cx9-multiport.py --apply
RemainAfterExit=yes
TimeoutStartSec=5min
StandardOutput=journal+console
StandardError=journal+console

[Install]
WantedBy=multi-user.target
'''
 if unit.exists() and unit.read_text()!=content:raise ValueError('preserve existing boot unit')
 unit.write_text(content)
 for service in ('ovs-vswitchd','dpu-agent'):
  folder=Path('/etc/systemd/system')/(service+'.service.d');folder.mkdir(exist_ok=True)
  p=folder/'80-vmctl-cx9-multiport.conf'
  dropin='[Unit]\nRequires=vmctl-lab-cx9-multiport.service\nAfter=vmctl-lab-cx9-multiport.service\n'
  if p.exists() and p.read_text()!=dropin:raise ValueError('preserve existing service ordering')
  p.write_text(dropin)
 run('systemctl','daemon-reload')
 run('systemd-analyze','verify',str(unit))
 run('systemctl','enable',unit.name)
 print('CX9-only boot configuration installed; will apply after next driver startup')

if __name__=='__main__':
 parser=argparse.ArgumentParser(description=__doc__)
 group=parser.add_mutually_exclusive_group(required=True);group.add_argument('--apply',action='store_true');group.add_argument('--install',type=Path)
 args=parser.parse_args()
 if args.apply:apply()
 else:install(json.loads(args.install.read_text()))
