#!/usr/bin/env python3
"""Verify that a same-partition host ping produces VXLAN with the requested VNI."""
import argparse
from pathlib import Path
import subprocess
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--vni', type=int, required=True)
parser.add_argument('--evidence', type=Path, required=True)
args = parser.parse_args()
if not 0 < args.vni <= 1048575:
    parser.error('VNI must fit Weave\'s supported range')
args.evidence.mkdir(parents=True, exist_ok=True)
packet_filter = f'udp dst port 4789 and dst host 10.250.0.3 and udp[12:4] = {args.vni << 8}'
with subprocess.Popen(['vm', 'shell', 'nico-svpc-control-a', '--', 'sudo', 'timeout', '15',
                       'tcpdump', '-l', '-nn', '-vv', '-i', 'ens18np0', '-c', '1', packet_filter],
                      text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as capture:
    time.sleep(1)
    ping = subprocess.run(['vm', 'shell', 'nico-svpc-host-a', '--', 'ping', '-c', '5', '-W', '1',
                           '-I', 'ens18np0', '10.26.0.3'], capture_output=True, text=True, timeout=20)
    try:
        output, errors = capture.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        capture.kill()
        capture.communicate()
        raise SystemExit('capture did not terminate')
    (args.evidence / 'vxlan.txt').write_text(output + errors)
    (args.evidence / 'vxlan-ping.txt').write_text(ping.stdout + ping.stderr)
    if capture.returncode or ping.returncode or f'vni {args.vni}' not in output or 'ICMP echo request' not in output:
        raise SystemExit('VXLAN packet/ping verification failed; inspect evidence')
print(f'PASS: captured ICMP echo request inside VXLAN VNI {args.vni}')
