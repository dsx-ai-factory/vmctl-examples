#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Add virtual-board configuration to NICo's native DOCA flavor, outside the BFB."""
import base64
import gzip
import importlib.util
import json
from pathlib import Path
import sys
import yaml


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace('-', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compact_install_hook(script):
    # DPF embeds the complete flavor in cloud-init as well as executing its
    # bf.cfg parameters. Keep this repeated early-install payload small enough
    # for the vendor's 128 KiB bf.cfg limit, without changing its file contents.
    payload = (script + '\nrshim_install_platform "$1"\n').encode()
    encoded = base64.b64encode(gzip.compress(payload, mtime=0)).decode()
    # The installer initramfs omits gzip. This hook runs after Ubuntu has been
    # extracted, so decode with its gzip while keeping file installation in
    # the outer installer namespace where the target is mounted at /mnt.
    return '''rshim_install_platform() (
  set -o pipefail
  printf '%s' ''' + encoded + ''' | base64 -d | chroot "${1:-/mnt}" /usr/bin/gzip -d | bash -s -- "${1:-/mnt}"
)
'''


def prepare(repo, *, bf4=False):
    repo = Path(repo)
    example = repo / 'examples/nico-local'
    platform = repo / 'examples/dpf'
    runtime = repo / 'library/dpu/build'
    flavor = yaml.safe_load((example / 'flavors/doca-on-v1.yaml').read_text())['spec']
    common = yaml.safe_load((platform / 'flavor.yaml').read_text())['spec']
    # Keep NICo's zero-trust mode, VF allocation, HBN configuration and vendor
    # CNI. Only the physical boot media and virtual platform setup differ.
    flavor['bfcfgParameters'] = [p for p in common['bfcfgParameters']
                                 if not p.startswith('for partition')]
    files = flavor['configFiles']
    native_paths = {entry['path'] for entry in files}

    def add(path, raw, mode='0644'):
        files[:] = [f for f in files if f['path'] != path]
        files.append(dict(operation='override', path=path, permissions=mode, raw=raw))

    for source, target, mode in [
        ('native-ovs.sh', '/usr/local/libexec/nico-local-native-ovs', '0755'),
        ('20-nico-doca.conf', '/etc/systemd/system/ovs-vswitchd.service.d/20-nico-doca.conf', '0644'),
        ('30-initial-config.conf', '/etc/systemd/system/ovs-vswitchd.service.d/30-initial-config.conf', '0644'),
        ('nico-local-ovs-sockets.service', '/etc/systemd/system/nico-local-ovs-sockets.service', '0644'),
        ('configure-kubelet-node-ip.sh', '/usr/local/libexec/nico-local-configure-kubelet-node-ip', '0755'),
        ('configure-hbn-apparmor.sh', '/usr/local/libexec/nico-local-configure-hbn-apparmor', '0755'),
        ('nico-local-dpf.tmpfiles.conf', '/etc/tmpfiles.d/nico-local-dpf.conf', '0644'),
        ('disable-gro.py', '/usr/local/libexec/nico-local-disable-gro', '0755'),
        ('nico-local-disable-gro.service', '/etc/systemd/system/nico-local-disable-gro.service', '0644'),
        ('nico-local-disable-gro.timer', '/etc/systemd/system/nico-local-disable-gro.timer', '0644'),
        ('nico-local-dpf.modules.conf', '/etc/modules-load.d/nico-local-dpf.conf', '0644'),
        ('00-vm-nico-pf.network', '/etc/systemd/network/00-vm-nico-pf.network', '0644'),
        ('99-loopback.conf', '/etc/cni/net.d/99-loopback.conf', '0644'),
    ]:
        add(target, (runtime / source).read_text(), mode)
    add('/usr/local/libexec/rshim-platform-network', (platform / 'native-network.sh').read_text(), '0755')
    add('/usr/local/libexec/rshim-bfrshlog', (platform / 'guest-log.py').read_text(), '0755')
    add('/usr/local/libexec/rshim-cloud-config', (repo / 'examples/rshim/cloud-config.py').read_text())
    add('/etc/modprobe.d/mlnx-bf.conf', 'install ib_umad /sbin/modprobe --ignore-install ib_umad $CMDLINE_OPTS\n')
    bfup_dropin = '''[Service]
BindReadOnlyPaths=/usr/local/libexec/rshim-bfrshlog:/usr/bin/bfrshlog
StandardOutput=tty
TTYPath=/dev/ttyAMA0
'''
    add('/etc/systemd/system/bfup.service.d/10-rshim-log.conf', bfup_dropin)
    add('/etc/systemd/system/rshim-platform-network.service', '''[Unit]
Description=Configure virtual DPU uplinks before DPF and NICo
DefaultDependencies=no
Wants=systemd-udev-settle.service
After=local-fs.target systemd-modules-load.service systemd-udev-settle.service openibd.service
Before=cloud-init-local.service network-pre.target dpu-agent.service
[Service]
Type=oneshot
ExecStart=/usr/local/libexec/rshim-platform-network
RemainAfterExit=yes
[Install]
WantedBy=sysinit.target
''')
    add('/usr/local/libexec/nico-local-hbn-logrotate', (example / 'hbn-logrotate.py').read_text(), '0755')
    add('/etc/systemd/system/nico-local-hbn-logrotate.service', '''[Unit]
Description=Configure NVUE log rotation for each new HBN container
After=containerd.service
[Service]
Type=oneshot
RuntimeDirectory=nico-local-hbn-logrotate
RuntimeDirectoryPreserve=yes
ExecStart=/usr/local/libexec/nico-local-hbn-logrotate
TimeoutStartSec=30s
''')
    add('/etc/systemd/system/nico-local-hbn-logrotate.timer', '''[Unit]
Description=Check for replacement HBN containers
[Timer]
OnActiveSec=10s
OnUnitInactiveSec=30s
AccuracySec=1s
''')
    add('/etc/systemd/system/kubelet.service.d/20-nico-local.conf', '''[Unit]
Wants=nico-local-hbn-logrotate.timer
[Service]
ExecStartPre=/usr/bin/rdma system set netns exclusive
ExecStartPre=/usr/local/libexec/nico-local-configure-kubelet-node-ip
EnvironmentFile=-/etc/default/kubelet
''')
    add('/etc/systemd/system/dpu-agent.service.d/10-rshim-network.conf', '''[Unit]
Requires=rshim-platform-network.service
After=rshim-platform-network.service
[Service]
ExecStart=
ExecStart=/bin/bash -c '/opt/dpf/dpuagent $(cat /opt/dpf/dpuagent.conf) --skip-reboot-method-discovery'
''')
    # These settings previously came from the custom DPU image. Match the
    # rendered MACs so the same flavor covers every supported host count.
    topology = load(example / 'render-stack.py').render(7)
    network = {'version': 2, 'renderer': 'networkd', 'ethernets': {}}
    registries = set()
    for n in range(1, 8):
        dpu = topology['vms'][f'nico-local-dpf-dpu-{n}']
        env = {key: value['value'] for key, value in dpu['env'].items()}
        registries.add(env['NICO_DPF_REGISTRY'])
        network['ethernets'][f'dpu_oob_{n}'] = {
            'match': {'macaddress': dpu['nics'][0]['mac']},
            'set-name': 'oob_net0', 'dhcp4': True, 'dhcp-identifier': 'mac',
            'dhcp4-overrides': {'use-routes': False}, 'optional': True,
            'routes': [
                {'to': '10.96.0.0/12', 'scope': 'link', 'metric': 1024},
                {'to': env['NICO_SITE_ADMIN_PREFIX'],
                 'via': env['NICO_SITE_BMC_GATEWAY'], 'metric': 1024},
                {'to': '192.168.51.0/24', 'via': '192.168.50.250', 'metric': 1024},
            ],
        }
        for nic, name, mtu in zip(dpu['nics'][1:4], ('p0virt', 'p1virt', 'host0'), (9216, 9216, 9000)):
            network['ethernets'][f'dpu_{name}_{n}'] = {
                'match': {'macaddress': nic['mac']}, 'set-name': name,
                'dhcp4': False, 'dhcp6': False, 'link-local': [],
                'accept-ra': False, 'optional': True, 'mtu': mtu,
            }
    network['ethernets']['tmfifo_net0'] = {
        'match': {'macaddress': '02:00:00:00:00:01'}, 'set-name': 'tmfifo_net0',
        'dhcp4': False, 'addresses': ['fe80::2/64']}
    # Installing the stock BFB replaces the root image's egress DHCP config.
    # Explicit virtio links above are renamed before networkd configures them;
    # net.ifnames=0 leaves only vmctl's additional egress NIC named eth*. Its
    # ordinal/MAC are runtime details. The driver match excludes native mlx5
    # interfaces while DHCP supplies the external registry route. Keep DNS
    # on OOB's site resolver, which serves .forge and forwards public queries;
    # an external egress resolver can otherwise return NXDOMAIN from CoreDNS.
    network['ethernets']['vm_egress'] = {
        'match': {'name': 'eth*', 'driver': 'virtio_net'},
        'dhcp4': True, 'dhcp4-overrides': {'use-routes': True, 'use-dns': False},
        'optional': True,
    }
    add('/etc/netplan/40-vmctl-platform.yaml', yaml.safe_dump({'network': network}), '0600')
    # The stock containerd configuration already selects certs.d. Keep it;
    # DPF's registryEndpoint option instead rewrites the nvcr.io mirror and
    # removes config_path, which would disable this lab registry entry.
    if len(registries) != 1:
        raise ValueError('All DPUs sharing the stock flavor must use the same registry')
    registry = next(iter(registries))
    add(f'/etc/containerd/certs.d/{registry}/hosts.toml', f'''server = "http://{registry}"

[host."http://{registry}"]
  capabilities = ["pull", "resolve"]
''')
    flavor['grub']['kernelParameters'] += common['grub']['kernelParameters']
    # native-ovs reserves 512 pages through nr_hugepages, which uses the
    # default pool. Select the same 2 MiB pool requested by NICo's flavor.
    flavor['grub']['kernelParameters'].append('default_hugepagesz=2M')
    if bf4:
        # ISO provisioning consumes cloud-init files directly, without bf.cfg hooks.
        flavor['bfcfgParameters'] = ['UPDATE_ATF_UEFI=yes', 'UPDATE_DPU_OS=yes', 'WITH_NIC_FW_UPDATE=yes']
        for device in flavor['nvconfig']:
            device['parameters'] = [
                'PF_SF_BAR_SIZE=14' if p.startswith('PF_SF_BAR_SIZE=') else p
                for p in device['parameters'] if not p.startswith(('HIDE_PORT2_PF=', 'NUM_OF_PF='))]
        del network['ethernets']['tmfifo_net0']
        network["ethernets"]["vm_first_boot"] = dict(network["ethernets"]["vm_egress"], match={"name": "ens8f0"})
        add('/etc/netplan/40-vmctl-platform.yaml', yaml.safe_dump({'network': network}), '0600')
        files[:] = [f for f in files if 'rshim' not in f['path']]
        # Match the BF4 DOCA SF probe options and external controller.
        ovs = (runtime / 'native-ovs.sh').read_text()
        for old, new in [('representor=pf0vf65535', 'representor=c1pf0vf65535'),
                         (',probe_opt_en=1', '')]:
            if old not in ovs:
                raise ValueError(f'Unexpected native OVS script, missing {old}')
            ovs = ovs.replace(old, new)
        add('/usr/local/libexec/nico-local-native-ovs', ovs, '0755')
        add("/etc/systemd/system/ovs-vswitchd.service.d/50-lab-timeout.conf", "[Service]\nTimeoutStartSec=35min\n")
        add('/usr/local/libexec/nico-local-bf4-switch', (example / 'bf4-switch.sh').read_text(), '0755')
        add('/etc/systemd/system/dpu-agent.service.d/10-virtual-board.conf', """[Unit]
After=ovsdb-server.service
Wants=ovsdb-server.service
[Service]
ExecStartPre=/usr/local/libexec/nico-local-bf4-switch
ExecStart=
ExecStart=/bin/bash -c '/opt/dpf/dpuagent $(cat /opt/dpf/dpuagent.conf) --skip-reboot-method-discovery --skip-nvconfig'
""")
        return flavor
    module = load(platform / 'platform-config.py')
    flavor['bfcfgParameters'].append(compact_install_hook(module.install_hook(files)))
    # The platform files must exist before first boot; the hook installs them
    # all. Repeating them as cloud-init write_files and in its flavor snapshot
    # exceeds bf.cfg's size limit. Retain NICo's native cloud-init configuration.
    flavor['configFiles'] = [entry for entry in files if entry['path'] in native_paths]
    flavor['bfcfgParameters'].append('''
for partition in 1 2 3 4 5; do
  ln -sfn "vda${partition}" "/dev/vdap${partition}"
done
bfb_custom_action1() {
  rshim_install_platform || return
  chroot /mnt python3 /usr/local/libexec/rshim-cloud-config || return
  chroot /mnt /usr/local/libexec/nico-local-configure-hbn-apparmor || return
  chroot /mnt systemctl enable nico-local-ovs-sockets.service nico-local-disable-gro.timer || return
  sed -i 's/earlycon=pl011,0x01000000/earlycon=pl011,0x9000000/g; s/earlycon=pl011,0x13010000/earlycon=pl011,0x9000000/g' /mnt/etc/default/grub || return
  chroot /mnt update-grub || return
  chroot /mnt useradd -m -s /bin/bash rshimdebug || return
  printf 'rshimdebug:rshim-disposable-test\\n' | chroot /mnt chpasswd || return
  printf 'rshimdebug ALL=(ALL) NOPASSWD: ALL\\n' >/mnt/etc/sudoers.d/rshim-console-test || return
  chmod 0440 /mnt/etc/sudoers.d/rshim-console-test || return
  chroot /mnt systemctl enable serial-getty@ttyAMA0.service
}
''')
    return flavor


if __name__ == '__main__':
    try:
        print(json.dumps(prepare(Path(__file__).resolve().parents[3])))
    except (OSError, ValueError, KeyError, yaml.YAMLError) as error:
        sys.exit(f'Cannot prepare NICo stock-BFB flavor: {error}')
