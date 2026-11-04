#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import json, select, socket, sys, time
mode, interface = sys.argv[1:3]
with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3)) as wire:
    wire.bind((interface, 0))
    if mode == 'send':
        for encoded in json.loads(sys.argv[3]):
            frame=bytes.fromhex(encoded)
            for _ in range(3):
                count=wire.send(frame)
                if count != len(frame): raise RuntimeError(f'short send {count}/{len(frame)}')
                time.sleep(.05)
    elif mode in ('listen', 'capture'):
        deadline=time.monotonic()+float(sys.argv[3])
        frames=[]
        wire.settimeout(.25)
        print('READY',flush=True)
        while time.monotonic()<deadline:
            if mode == 'capture':
                readable, _, _ = select.select([wire, sys.stdin], [], [], .25)
                if sys.stdin in readable:
                    command = sys.stdin.readline()
                    if command != 'stop\n': raise ValueError(f'expected stop, received {command!r}')
                    break
                if wire not in readable: continue
            try: data, address=wire.recvfrom(65535)
            except TimeoutError: continue
            if b'MLX5QUAL:' in data and address[2] != socket.PACKET_OUTGOING:
                frames.append(data.hex())
        print(json.dumps(frames),flush=True)
    else: raise ValueError(f'unknown mode {mode}')
