#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Adapt the verified BF-26.04-8 binaries for the larger virtual USB FIFO."""
import hashlib
import struct

DAEMON_SHA256 = '58c02b1046f151adef7e0ea377421522f8dc4165e7cdb6072ca442cb49afc70c'
PATCHED_SHA256 = '9f5add6399eff22cb6688ef34b7f0784da0ade29369bdb9143f662f71571122b'
DOWNLOAD_SHA256 = '5f7f0e4e3f252658fdbd44501f9000200797e1e6a6b8a92fd60a36f6a6f66719'


def patch_daemon(data):
    if hashlib.sha256(data).hexdigest() != DAEMON_SHA256:
        raise ValueError('unexpected stock BMC RShim daemon')
    result = bytearray(data)
    # Instruction offsets in the pinned daemon: two allocations, two byte
    # limits, and the USB FIFO word count. Verify both input and output.
    for offset, old, new in ((0xa2d8, 0xe3a00901, 0xe3a00802),
                             (0xa2f4, 0xe3a00901, 0xe3a00802),
                             (0x6f4c, 0xe3540901, 0xe3540802),
                             (0x6f54, 0x23a04901, 0x23a04802),
                             (0xf9d0, 0xe2733b01, 0xe2733901)):
        if struct.unpack_from('<I', result, offset)[0] != old:
            raise ValueError(f'unexpected RShim instruction at {offset:#x}')
        struct.pack_into('<I', result, offset, new)
    if hashlib.sha256(result).hexdigest() != PATCHED_SHA256:
        raise ValueError('patched RShim daemon digest mismatch')
    return bytes(result)


def patch_download(data):
    if hashlib.sha256(data).hexdigest() != DOWNLOAD_SHA256:
        raise ValueError('unexpected stock BMC downloader')
    lines = data.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line.lstrip().startswith(b'curl ') and
               b'curl_options' in line and b'outputPath' in line and b'"$url"' in line]
    if len(matches) != 1:
        raise ValueError('expected one BFB download command')
    i = matches[0]
    original = lines[i].rstrip(b'\r\n')
    lines[i] = b'''if [[ "$outputPath" =~ ^/dev/rshim[0-9]+/boot$ && -c "$outputPath" ]]; then
    /usr/local/libexec/nico-bfb-writer "$outputPath" "${curl_options[@]}" --output - --write-out '%{stderr}%{json}\\n' -- "$url" >>"$LOG_FILE" 2>&1 < /dev/null &
else
''' + original + b'\nfi\n'
    return b''.join(lines)
