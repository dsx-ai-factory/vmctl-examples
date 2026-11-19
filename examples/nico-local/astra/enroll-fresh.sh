#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
# Fresh-stack enrollment through the existing example admin workflow.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
export NICO_LOCAL_HOST_COUNT=2 NICO_LOCAL_PORT_OFFSET=10000 NICO_LOCAL_NVLINK=true
export NICO_LOCAL_STACK_FILE="$here/vm.yaml"
# Factory activation requires fully stopped targets. This workflow is only for
# fresh, unenrolled DPUs; leave them stopped if initialization fails.
for node in 1 2; do vm kill "nico-local-dpf-dpu-$node"; done
python3 "$here/bmc/initialize-firmware.py"
for node in 1 2; do vm start "nico-local-dpf-dpu-$node"; done
umask 077
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
python3 - "$here" >"$work/enroll.sh" <<'PY'
import json, runpy, shlex, sys
from pathlib import Path
here=Path(sys.argv[1])
placed_nics=runpy.run_path(str(here/'enroll-placement.py'))['placed_nics']
placements=json.loads((here/'placement-nics.json').read_text())
def command(*args):
    print('"$cli" '+shlex.join(args)+' >/dev/null')
print('set -eu')
for rail in range(4):
    for side in range(2):
        command('--cloud-unsafe-op=admin','network-segment','create',
                '--name',f'nico-astra-r{rail}-s{side}','--segment-type','underlay',
                '--prefix',f'100.{96+side*8+rail}.0.0/24','--reserve-first','1','--mtu','9000')
for node in (1,2):
    nics=placed_nics([],placements[str(node)],f'02:00:00:{node:02x}:00:02')
    # Admin CLI accepts the inventory model's enum spellings and numeric segment types.
    for nic in nics:
        nic['role']='host'
        nic['ip_allocation']='fixed' if nic.get('fixed_ip') else 'dynamic'
        nic['network_segment_type']=1 if nic.get('primary') else 2
    command('expected-machine','add','--bmc-mac-address',f'02:00:00:{node:02x}:00:04',
            '--bmc-username','root','--bmc-password','factory_password',
            '--chassis-serial-number',f'020000{node:02x}0004',
            '--fallback-dpu-serial-number',f'MT020000{node:02x}0003',
            '--meta-name',f'nico-local-dpf-host-{node}',
            '--rack_id','nico-local-nvlink-rack','--dpf-enabled','true',
            '--disable-lockdown','true','--interfaces',json.dumps(nics))
    print(f"printf 'Registered host {node} with its BF4 boot interface and 32 CX9 placements\\n'")
PY
bash "$here/../nvlink-enroll.sh"
bash "$here/../nico-admin.sh" astra-enroll "$work/enroll.sh"
# Reannounce the BMC leases after their expected-machine records exist. The
# pinned ARM64 BMC image places its management NIC at ens3f0.
for role in host-bmc dpu-bmc; do
    for node in 1 2; do
        vm shell "nico-local-dpf-$role-$node" -- sudo networkctl renew ens3f0
    done
done
