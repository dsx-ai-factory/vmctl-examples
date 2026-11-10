#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import pathlib, subprocess, sys, yaml
half=int(sys.argv[1]);assert half in (0,1)
p=pathlib.Path('/etc/netplan/90-astra-fabric.yaml')
eths={}
for node in (1,2):
 for group in range(half*4,half*4+4):
  for plane in range(4):
   name=f'n{node}g{group}p{plane}'
   eths[name]={'match':{'macaddress':f'02:61:{node:02x}:{group:02x}:{plane:02x}:01'},'set-name':name,'dhcp4':False,'dhcp6':False,'mtu':9216,'optional':True,'link-local':[]}
data={'network':{'version':2,'renderer':'networkd','ethernets':eths}};net=data['network']
for e in net['ethernets'].values():e.pop('addresses',None)
p.write_text(yaml.safe_dump(data));p.chmod(0o600)
subprocess.run(['netplan','generate'],check=True)
subprocess.run(['netplan','apply'],check=True)
script='''#!/usr/bin/python3
import subprocess,time
half=HALF
def run(*args):subprocess.run(args,check=True)
for plane in range(4):
 ns=f'astra-plane{plane}'
 if ns not in subprocess.check_output(['ip','netns','list'],text=True):run('ip','netns','add',ns)
 run('ip','-n',ns,'link','set','lo','up')
 for node in (1,2):
  for group in range(half*4,half*4+4):
   name=f'n{node}g{group}p{plane}'
   if subprocess.run(['ip','-n',ns,'link','show',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
    for attempt in range(60):
     if subprocess.run(['ip','link','show',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:break
     time.sleep(1)
    run('ip','link','set',name,'nomaster')
    run('ip','link','set',name,'netns',ns)
   rail,sw=divmod(group,2)
   run('ip','-n',ns,'link','set',name,'address',f'02:61:{node:02x}:{group:02x}:00:01')
   run('ip','-n',ns,'addr','replace',f'100.{96+sw*8+rail}.0.{211+node*2}/31','dev',name)
   run('ip','-n',ns,'link','set',name,'mtu','9216','up')
 run('ip','netns','exec',ns,'sysctl','-q','-w','net.ipv4.ip_forward=1','net.ipv4.conf.all.rp_filter=0','net.ipv4.conf.default.rp_filter=0')
for node in (1,2):
 for group in range(half*4,half*4+4):
  name=f'n{node}g{group}'
  if subprocess.run(['ip','link','show',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:run('ip','link','del',name,'type','bridge')
'''.replace('HALF',str(half))
path=pathlib.Path('/usr/local/sbin/nico-astra-plane-routing');path.write_text(script);path.chmod(0o755)
unit=pathlib.Path('/etc/systemd/system/nico-astra-plane-routing.service')
unit.write_text('[Unit]\nDescription=Nico lab independent ASTRA plane routing\nAfter=network-online.target\nWants=network-online.target\n[Service]\nType=oneshot\nExecStart=/usr/local/sbin/nico-astra-plane-routing\nRemainAfterExit=yes\n[Install]\nWantedBy=multi-user.target\n')
subprocess.run(['systemctl','daemon-reload'],check=True)
subprocess.run(['systemctl','enable','nico-astra-plane-routing.service'],check=True)
subprocess.run(['systemctl','restart','nico-astra-plane-routing.service'],check=True)
subprocess.run(['ip','-n','astra-plane3','route'],check=True)
