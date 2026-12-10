# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Attach BlueField inventory and the stock BMC board to a NICo topology."""

from pathlib import Path
import uuid


def apply(stack, count, root, versions):
    root = Path(root)
    prefix = 'nico-local-dpf'
    for index in range(1, count + 1):
        bmc_name = f'{prefix}-dpu-bmc-{index}'
        dpu_name = f'{prefix}-dpu-{index}'
        nic_name = f'mlx5nic-{index}'
        rshim_name = f'rshim-{index}'
        fru_name = f'bluefield-fru-{index}'
        mctp_name = f'nico-mctp-{index}'
        old = stack['vms'][bmc_name]
        dpu = stack['vms'][dpu_name]
        mac = stack['devices'][nic_name]['parameters']['mac']
        value = int(mac.replace(':', ''), 16)
        ports = [(value + delta).to_bytes(6, 'big').hex(':') for delta in (255, 254)]
        digits = mac.replace(':', '').lower()
        guid = f'{digits[:4]}:{digits[4:6]}03:00{digits[6:8]}:{digits[8:]}'
        management_network = old['nics'][0]['network']
        oob = [nic['mac'] for nic in dpu['nics'] if nic['network'] == management_network]
        if len(oob) != 1:
            raise ValueError(f'{dpu_name} must have exactly one OOB NIC')
        stack['devices'][rshim_name]['parameters'] = {'usb_only': 'true', 'usb_boot_fifo_kib': '128'}
        stack['devices'][fru_name] = {
            'build': str(root / 'devices/bluefield-fru'),
            'parameters': {
                'serial_number': dpu['smbios']['serial'], 'management_mac': old['nics'][0]['mac'],
                'pf0_mac': mac, 'port0_mac': ports[0], 'port1_mac': ports[1],
                'oob_mac': oob[0], 'system_image_guid': guid,
                'uefi_version': versions['uefi'], 'bsp_version': versions['bsp'],
            },
        }
        stack['devices'][mctp_name] = {
            'build': str(root / 'examples/nico-local/mctp-device'),
            'parameters': {
                'uuid': str(uuid.uuid5(uuid.NAMESPACE_URL, f'nico-mctp:{dpu["smbios"]["serial"]}')),
                'uefi_version': versions['uefi'],
            },
        }
        dpu['devices']['mctp-boot'] = {'source': mctp_name, 'port': 'boot'}
        network = old['devices']['rshim']['network']
        stack['vms'][bmc_name] = {
            'board': {'type': 'bluefield3-bmc', 'options': {'fmc-model': 'mx66u51235f'}},
            'firmware': str(root / 'examples/nico-local/output/stock-bmc/firmware.mtd'),
            'image': {'tag': f'nico-local-dpf/stock-bmc-{index}',
                      'build': {'path': str(root / f'examples/nico-local/output/stock-bmc/{index}')}},
            'nics': old['nics'], 'allow_egress': False,
            'devices': {'board_power': old['devices']['board_power'],
                        'rshim': {'source': rshim_name, 'port': 'host', 'network': network},
                        'fru': {'source': fru_name, 'port': 'fru'},
                        'ipmb': {'source': fru_name, 'port': 'ipmb'},
                        'mctp': {'source': mctp_name, 'port': 'ncsi'}},
        }
