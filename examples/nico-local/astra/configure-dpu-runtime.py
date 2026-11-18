#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Apply the ASTRA guest's management, NAT, registry and CNI configuration."""
from pathlib import Path
import json,subprocess,time,ipaddress,yaml
# Pin kubelet before adding NAT egress; each VM has the same isolated NAT IP.
addresses=json.loads(subprocess.check_output(['ip','-j','-4','addr','show','dev','oob_net0']))
ips=[a['local'] for d in addresses for a in d['addr_info'] if a.get('scope')=='global']
assert len(ips)==1 and ipaddress.ip_address(ips[0]) in ipaddress.ip_network('192.168.50.0/24'),ips
p=Path('/etc/default/kubelet');s=p.read_text()
expected='KUBELET_EXTRA_ARGS="--node-ip='+ips[0]+'"\n'
assert s.strip() in ('KUBELET_EXTRA_ARGS=',expected.strip()),'preserve unexpected kubelet arguments'
if s != expected:
 backup=p.with_name('kubelet.before-nico-node-ip')
 if not backup.exists():backup.write_text(s)
 p.write_text(expected)
 if subprocess.run(['systemctl','is-active','--quiet','kubelet']).returncode == 0:
  subprocess.run(['systemctl','restart','kubelet'],check=True)
p=Path('/etc/netplan/95-vmctl-oob.yaml')
config=yaml.safe_load(p.read_text())
ethernets=config['network']['ethernets']
# Merge with DPF's generated oob_net0 definition instead of creating a second
# networkd .network file that loses to its earlier lexical match.
if 'vmctl-oob' in ethernets:
 assert 'oob_net0' not in ethernets, 'ambiguous OOB definitions'
 ethernets['oob_net0']=ethernets.pop('vmctl-oob')
oob=ethernets['oob_net0']
assert oob['set-name']=='oob_net0' and oob['dhcp4'] is True
oob['routes']=[{'to':'10.96.0.0/12','via':'192.168.50.232'},
               {'to':'192.168.51.0/24','via':'192.168.50.1','metric':50}]
p.write_text(yaml.safe_dump(config,sort_keys=False));p.chmod(0o600)
p=Path('/etc/containerd/certs.d/192.168.50.250:32000/hosts.toml')
p.parent.mkdir(parents=True,exist_ok=True)
p.write_text('server = "http://192.168.50.250:32000"\n[host."http://192.168.50.250:32000"]\n  capabilities = ["pull", "resolve"]\n');p.chmod(0o644)
p=Path('/etc/netplan/96-vmctl-egress.yaml')
p.write_text('''network:
  version: 2
  ethernets:
    vmctl-egress:
      match:
        macaddress: "52:54:00:12:34:56"
      dhcp4: true
      dhcp4-overrides:
        route-metric: 50
        use-dns: false
        use-domains: false
      optional: true
''');p.chmod(0o600)
subprocess.run(['netplan','generate'],check=True)
# Only these two lab interfaces changed. Avoid retriggering udev for every SF
# while DPF is concurrently creating/rebinding their netdevs.
links=json.loads(subprocess.check_output(['ip','-j','link']))
egress=[link['ifname'] for link in links if link.get('address')=='52:54:00:12:34:56']
assert len(egress)==1, 'expected one isolated NAT interface'
subprocess.run(['networkctl','reload'],check=True)
subprocess.run(['networkctl','reconfigure','oob_net0',egress[0]],check=True)
p=Path('/etc/cni/net.d/99-loopback.conf')
x=json.loads(p.read_text());assert x['type']=='loopback'
if not x.get('name'):
 backup=p.with_suffix('.conf.before-nico-runtime')
 if not backup.exists():backup.write_text(p.read_text());backup.chmod(0o600)
 x['name']='loopback';p.write_text(json.dumps(x,indent=2)+'\n');p.chmod(0o644)
p=Path('/etc/containerd/config-mlnx.toml')
s=p.read_text()
if 'k8s.gcr.io/pause:3.9' in s:
 backup=p.with_suffix('.toml.before-nico-runtime')
 if not backup.exists():backup.write_text(s);backup.chmod(0o600)
 p.write_text(s.replace('k8s.gcr.io/pause:3.9','registry.k8s.io/pause:3.9'))
 subprocess.run(['systemctl','restart','containerd'],check=True)
subprocess.run(['ip','-4','route','show','default'],check=True)
for url in ['https://registry.k8s.io/v2/','https://nvcr.io/v2/']:
 for attempt in range(10):
  result=subprocess.run(['curl','--head','--silent','--show-error','--max-time','15',url],capture_output=True,text=True)
  if result.returncode==0:
   print(result.stdout);break
  if attempt==9:
   raise RuntimeError('registry connectivity did not settle: '+result.stderr.strip())
  time.sleep(2)
# The LLDP sidecar mounts host /run read-only. Pre-create the empty nested
# mountpoint so runc can mount Kubernetes' projected token without mkdir on
# that read-only parent. This contains no credentials on the host.
p=Path('/etc/tmpfiles.d/vmctl-agent-mounts.conf')
p.write_text('d /run/secrets/kubernetes.io/serviceaccount 0755 root root -\n')
subprocess.run(['systemd-tmpfiles','--create',str(p)],check=True)
# The emulated 32-function fabric can take longer than the stock five-minute
# OVS startup deadline while DOCA opens all uplinks and representors.
p=Path('/etc/systemd/system/ovs-vswitchd.service.d/90-vmctl-startup.conf')
p.parent.mkdir(parents=True,exist_ok=True)
p.write_text('[Service]\nTimeoutStartSec=15min\n')
subprocess.run(['systemctl','daemon-reload'],check=True)
print('runtime network and CNI configuration applied')
