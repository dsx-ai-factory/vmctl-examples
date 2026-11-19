#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Correct the UART mapping inside an installed Nico lab DPU guest.

Uses the installed host vm CLI to operate the two explicitly named lab guests. Uses documented public factory GRUB credentials; no external
secret access, raw disk editing, lower-level hypervisor tools or ISO changes.
"""
from pathlib import Path
import argparse
import json
import os
import re
import select
import shlex
import subprocess
import time


def authenticate_console(send, until):
    # Managed console attachment may finish after the boot banner. Probe the
    # existing GRUB menu before waiting for boot output that has already passed.
    send(b'c')
    try:
        until(rb'Enter username:',1)
    except TimeoutError:
        # Escape is safe after the installed disk handoff. The BFB installer
        # may register ubuntu0 ahead of the firmware's NVMe fallback.
        until(rb'BdsDxe: starting Boot[^\n]*(?:NVMe|"ubuntu0" from HD\(1,GPT,)',180)
        send(b'\x1b')
        deadline=time.monotonic()+45
        while True:
            send(b'c')
            try:
                until(rb'Enter username:',0.25)
                break
            except TimeoutError:
                if time.monotonic()>=deadline:
                    raise RuntimeError('GRUB authentication prompt unavailable')
    send(b'\x08'*8+b'admin\n')
    until(rb'Enter password:',20)
    send(b'BlueField\n')
    authenticated=until(rb'(?:grub>|error: access denied)',20)
    if b'access denied' in authenticated[0]:
        raise RuntimeError('documented factory GRUB authentication rejected')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client',default='vm')
    parser.add_argument('--machine',required=True)
    parser.add_argument('--evidence',required=True,type=Path)
    args=parser.parse_args()
    cli=[args.client]
    name=args.machine
    if name not in ['nico-local-dpf-dpu-1','nico-local-dpf-dpu-2']: raise ValueError('unexpected lab machine')
    evidence=args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    result={'fullWeaveSuitePassed':False,'vendorISOChanged':False,'guestConsoleFix':False,
     'factoryCredentialSource':'https://networking-docs.nvidia.com/bsp/4.13.3/default-passwords-and-policies'}
    process=None
    output=None
    raw=bytearray()
    cursor=0

    def normalized():
        return re.sub(rb'\x1b\[[0-?]*[ -/]*[@-~]',b'',bytes(raw)).replace(b'\r',b'')

    def until(pattern,timeout):
        nonlocal cursor
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            content=normalized()
            match=re.search(pattern,content[cursor:],re.MULTILINE)
            if match:
                cursor+=match.end()
                return match
            if process.poll() is not None:
                raise RuntimeError('supported guest console exited before expected output')
            ready,_,_=select.select([process.stdout],[],[],0.2)
            if ready:
                chunk=os.read(process.stdout.fileno(),65536)
                if not chunk: raise RuntimeError('guest console closed')
                raw.extend(chunk)
                output.write(chunk);output.flush()
        raise TimeoutError(f'guest console did not produce {pattern!r}')

    def send(data):
        process.stdin.write(data);process.stdin.flush()

    def grub(command):
        start=len(normalized())
        send(command.encode()+b'\n')
        until(rb'grub>\s*',30)
        if re.search(rb'(?:^|\n)error:',normalized()[start:]):
            raise RuntimeError('GRUB rejected '+command.split()[0])

    try:
        subprocess.run(cli+['kill',name],check=True)
        subprocess.run(cli+['machine','detach-config-drive',name],check=True)
        output=(evidence/'console.txt').open('wb')
        # Attach as soon as the runtime is available. Waiting for `vm start`
        # to return can miss the vendor GRUB menu on this large PCI topology.
        starter=subprocess.Popen(cli+['start',name])
        attach_deadline=time.monotonic()+300
        while time.monotonic()<attach_deadline:
            if starter.poll() not in (None, 0):
                raise RuntimeError('managed VM start failed')
            process=subprocess.Popen(cli+['machine','console',name],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            try:
                until(rb'Connected to '+re.escape(name.encode())+rb'\.',15)
                break
            except (TimeoutError, RuntimeError):
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=5)
                raw.clear();cursor=0
                time.sleep(0.2)
        else:
            raise RuntimeError('managed console was not available during startup')
        authenticate_console(send,until)
        if starter.wait(timeout=300)!=0:
            raise RuntimeError('managed VM start failed after console attachment')
        result['factoryGRUBAuthentication']=True
        print('Authenticated to the lab DPU GRUB',flush=True)
        grub('set root=(hd0,gpt2)')
        grub('linux /boot/vmlinuz-7.0.0-1016-nvidia-64k root=/dev/nvme0n1p2 rw console=ttyAMA0 earlycon=pl011,0x09000000 fixrtc iommu.passthrough=1 modprobe.blacklist=mlx5_core,mlx5_ib init=/bin/bash')
        grub('initrd /boot/initrd.img-7.0.0-1016-nvidia-64k')
        send(b'boot\n')
        until(rb'(?:bash[^\n]*#|root[^\n]*#)',180)
        print('Installed vendor kernel reached its rescue shell',flush=True)
        machine=json.loads(subprocess.check_output(cli+['inspect',name]))
        publickey=machine['env']['VM_SSH_AUTHORIZED_KEY']
        if not publickey.startswith(('ssh-ed25519 ', 'ssh-rsa ', 'ecdsa-')): raise ValueError('missing managed public key')
        guest_script="printf '__VMCTL_KERNEL__='; uname -r\nmount -t proc proc /proc || true\nprintf '__VMCTL_ROOT__='; findmnt -n -o SOURCE /\nexport PATH=/usr/sbin:/usr/bin:/sbin:/bin\nmount -o remount,rw /\ncommand -v sshd\ncommand -v sudo\nif ! id vm >/dev/null 2>&1; then useradd -m -s /bin/bash vm; fi\ninstall -d -m 700 -o vm -g vm /home/vm/.ssh\nprintf '%s\\n' __PUBLICKEY__ > /home/vm/.ssh/authorized_keys\nchown vm:vm /home/vm/.ssh/authorized_keys\nchmod 600 /home/vm/.ssh/authorized_keys\nprintf 'vm ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/90-vmctl-guest\nchmod 440 /etc/sudoers.d/90-vmctl-guest\nvisudo -cf /etc/sudoers.d/90-vmctl-guest\nssh-keygen -A\ninstall -d -m 0755 /run/sshd\ncat > /etc/systemd/system/vmctl-sshd-vsock.socket <<'UNIT'\n[Unit]\nDescription=vmctl host-to-guest SSH management socket\n[Socket]\nListenStream=vsock::22\nAccept=yes\n[Install]\nWantedBy=sockets.target\nUNIT\ncat > /etc/systemd/system/vmctl-sshd-vsock@.service <<'UNIT'\n[Unit]\nDescription=vmctl host-to-guest SSH management connection\n[Service]\nExecStart=/usr/sbin/sshd -i -o PasswordAuthentication=no -o KbdInteractiveAuthentication=no -o AllowUsers=vm -o AuthorizedKeysFile=/home/vm/.ssh/authorized_keys\nStandardInput=socket\nRuntimeDirectory=sshd\nRuntimeDirectoryPreserve=yes\nUNIT\nsshd -t\nsystemctl --root=/ enable vmctl-sshd-vsock.socket\nsync\n".replace("__PUBLICKEY__",shlex.quote(publickey))
        guest_script += '\nexport PATH=/usr/sbin:/usr/bin:/sbin:/bin\n    mount -o remount,rw /\n    mountpoint -q /proc || mount -t proc proc /proc\n    printf \'__VMCTL_KERNEL__=\'; uname -r\n    printf \'__VMCTL_ROOT__=\'; findmnt -n -o SOURCE /\n    test "$(findmnt -n -o SOURCE /)" = /dev/nvme0n1p2\n    grep -q \'earlycon=pl011,0x01000000\' /etc/default/grub\n    cp /etc/default/grub /etc/default/grub.vmctl-vendor-original\n    sed -i \'s/earlycon=pl011,0x01000000/earlycon=pl011,0x09000000/g\' /etc/default/grub\n    update-grub\n    sync\n    \nexport PATH=/usr/sbin:/usr/bin:/sbin:/bin\nmountpoint -q /proc || mount -t proc proc /proc\nprintf \'__VMCTL_KERNEL__=\'; uname -r\nprintf \'__VMCTL_ROOT__=\'; findmnt -n -o SOURCE /\nmount -o remount,rw /\nsystemctl --root=/ mask serial-getty@ttyAMA1.service serial-getty@hvc0.service\nsync\n\nchmod 0644 /etc/systemd/system/vmctl-sshd-vsock.socket /etc/systemd/system/vmctl-sshd-vsock@.service\nsync\n'
        oob_script = Path(__file__).with_name('configure-dpu-oob.py').read_text()
        guest_script += '\npython3 -c ' + shlex.quote(oob_script) + ' ' + name.rsplit('-', 1)[1] + ' --offline\n'
        hugepages_unit = Path(__file__).with_name('vmctl-lab-hugepages.service').read_text()
        guest_script += '\nprintf %s ' + shlex.quote(hugepages_unit) + ' > /etc/systemd/system/vmctl-lab-hugepages.service\n'
        guest_script += 'systemctl --root=/ enable vmctl-lab-hugepages.service\nsync\n'
        (evidence/'guest-fix.sh').write_text(guest_script)
        send(('bash -ceu '+shlex.quote(guest_script)+"; printf '\\n__VMCTL_GUEST_EXIT__=%s\\n' \"$?\"\n").encode())
        status=until(rb'^__VMCTL_GUEST_EXIT__=(\d+)\s*$',120)
        if status[1]!=b'0': raise RuntimeError('guest console correction failed with status '+status[1].decode())
        content=normalized()
        root=re.search(rb'^__VMCTL_ROOT__=(\S+)',content,re.MULTILINE)
        kernel=re.search(rb'^__VMCTL_KERNEL__=(\S+)',content,re.MULTILINE)
        if root is None or root[1]!=b'/dev/nvme0n1p2' or kernel is None:
            raise RuntimeError('installed kernel/root evidence is incomplete')
        result.update(guestConsoleFix=True,rescueRoot=root[1].decode(),installedKernel=kernel[1].decode())
        print('Captured bootstrap diagnostics; rebooting normally',flush=True)
        send(b'sync; reboot -f\n')
        until(rb'Linux version 7\.0\.0-1016-nvidia-64k',180)
        result['normalInstalledKernelBoot']=True
        until(rb'EXT4-fs \(nvme0n1p2\): mounted filesystem',180)
        result['normalInstalledNVMeRootMounted']=True
        try:
            until(rb'(?:login:|Reached target[^\n]*Multi-User|multi-user\.target)',180)
            result['normalUserspaceReached']=True
        except TimeoutError:
            result['normalUserspaceReached']=False
            raise RuntimeError('installed kernel/root booted, but normal userspace was not observed')
        with (evidence/'machine.json').open('w') as stream:
            subprocess.run(cli+['inspect',name],stdout=stream,check=True)
        print(json.dumps(result,indent=2),flush=True)
    except Exception as error:
        result['error']=str(error)
        raise
    finally:
        (evidence/'results.json').write_text(json.dumps(result,indent=2)+'\n')
        if process and process.poll() is None:
            try:
                send(b'\n~.\n');process.wait(timeout=5)
            except (BrokenPipeError,subprocess.TimeoutExpired):
                process.terminate();process.wait(timeout=5)
        if output: output.close()
        # Keep the existing Nico fleet running; only close this console session.


if __name__=='__main__':
    main()
