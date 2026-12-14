#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Prepare BF-26.04-8 boot and writable flash inputs for the stock BMC."""
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

MIB = 1024 * 1024
PACKAGE_SHA256 = 'b6f4c7009afd049614ab8ac041ea9bdc8fa046117b2ab507b77b655dd6149bee'
FLASH_SHA256 = '1bb372d9f5b58ec260abaabd5f5d4cb4630392e30fb955429b24402b1be5c01e'


def firmware_bytes(path):
    data = Path(path).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest == PACKAGE_SHA256:
        data = data[1209:].ljust(64 * MIB, b'\xff')
    if len(data) != 64 * MIB or hashlib.sha256(data).hexdigest() != FLASH_SHA256:
        raise ValueError('expected the verified BF-26.04-8 package or boot flash')
    return data


def environment(mac):
    values = {
        'baudrate': '115200', 'bootargs': 'console=ttyS4,115200n8 mem.devmem=y root=/dev/ram rw loglevel=4',
        'bootcmd': 'bootm 20100000#conf-aspeed-bmc-nvidia-moonraker.dtb', 'bootdelay': '2',
        'stderr': 'serial@1e784000', 'stdin': 'serial@1e784000', 'stdout': 'serial@1e784000',
        'verify': 'yes', 'eth2addr': mac,
    }
    body = ('\0'.join(f'{k}={v}' for k, v in values.items()) + '\0\0').encode('ascii')
    body = body.ljust(0x40000 - 4, b'\0')
    return struct.pack('<I', zlib.crc32(body)) + body


def prepare(firmware, output, count):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    image = firmware_bytes(firmware)
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        temporary = Path(temporary)
        (temporary / 'firmware.mtd').write_bytes(image)
        os.replace(temporary / 'firmware.mtd', output / 'firmware.mtd')
        tools = Path(__file__).resolve().parent / 'stock-bmc'
        performance = runpy.run_path(str(tools / 'stock-bmc-performance.py'))

        def vendor_file(name):
            return subprocess.check_output(['unsquashfs', '-o', str(10 * MIB), '-cat',
                                            str(output / 'firmware.mtd'), name])

        daemon = performance['patch_daemon'](vendor_file('usr/sbin/rshim'))
        downloader = performance['patch_download'](vendor_file('usr/bin/http-download'))
        writer = temporary / 'nico-bfb-writer'
        subprocess.run(['go', 'build', '-buildvcs=false', '-trimpath', '-ldflags=-s -w',
                        '-o', str(writer), str(tools / 'bfb-writer.go')], check=True,
                       env={**os.environ, 'GOOS': 'linux', 'GOARCH': 'arm', 'GOARM': '7', 'CGO_ENABLED': '0'})
        for number in range(1, count + 1):
            work = temporary / str(number)
            overlay = work / 'root/cow'
            wants = overlay / 'etc/systemd/system/multi-user.target.wants'
            wants.mkdir(parents=True)
            (wants / 'rshim.service').symlink_to('/usr/lib/systemd/system/rshim.service')
            for name, data in (('usr/sbin/rshim', daemon), ('usr/bin/http-download', downloader),
                               ('usr/local/libexec/nico-bfb-writer', writer.read_bytes())):
                target = overlay / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                target.chmod(0o755)
            for parent, _, _ in os.walk(work / 'root'):
                Path(parent).chmod(0o755)
            jffs = work / 'rw.jffs2'
            subprocess.run(['mkfs.jffs2', '--little-endian', '--faketime', '--squash-uids',
                            '--eraseblock=65536', '--root', str(work / 'root'), '--output', str(jffs)], check=True)
            if jffs.stat().st_size > 16 * MIB:
                raise ValueError('BMC writable filesystem exceeds 16 MiB')
            raw = work / 'flash.raw'
            with raw.open('wb') as stream:
                for _ in range(128):
                    stream.write(b'\xff' * MIB)
                stream.seek(0)
                stream.write(environment(f'02:00:00:{number:02x}:00:01'))
                stream.write(jffs.read_bytes())
            context = output / str(number)
            (context / 'inputs').mkdir(parents=True, exist_ok=True)
            target = context / 'inputs/flash.qcow2'
            subprocess.run(['qemu-img', 'convert', '-f', 'raw', '-O', 'qcow2', '-c', str(raw), str(target)], check=True)
            shutil.copyfile(Path(__file__).with_name('stock-bmc-image.pkr.hcl'), context / 'Image.pkr.hcl')


if __name__ == '__main__':
    if len(sys.argv) != 4 or not sys.argv[3].isdigit() or not 1 <= int(sys.argv[3]) <= 7:
        sys.exit('usage: prepare-stock-bmc.py FIRMWARE OUTPUT HOST_COUNT')
    prepare(sys.argv[1], sys.argv[2], int(sys.argv[3]))
