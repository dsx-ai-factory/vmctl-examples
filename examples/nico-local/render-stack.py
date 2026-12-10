#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Expand the checked-in two-host topology without changing the stack schema."""
import copy
import json
import os
from pathlib import Path
import platform
import runpy
import sys

import yaml

EXAMPLE = Path(__file__).resolve().parent
PREFIX = "nico-local-dpf"
def render(count, native_arm=None, stock_bfb=None):
    if os.environ.get("NICO_LOCAL_GPU_HOSTS") or os.environ.get("NICO_LOCAL_NVLINK", "false") != "false":
        raise ValueError("simulated GPU discovery and NVLink rack mode are no longer supported")
    if not 1 <= count <= 7:
        raise ValueError("NICO_LOCAL_HOST_COUNT must be an integer from 1 through 7")
    stack = yaml.safe_load((EXAMPLE / "vm.yaml").read_text())
    if native_arm is None:
        native_arm = platform.machine() in ("aarch64", "arm64")
    if stock_bfb is None:
        mode = os.environ.get('NICO_LOCAL_BFB_MODE', 'repository')
        if mode not in ('repository', 'stock-rshim'):
            raise ValueError('NICO_LOCAL_BFB_MODE must be repository or stock-rshim')
        stock_bfb = mode == 'stock-rshim'
    if stock_bfb and not native_arm:
        raise ValueError('the stock BFB profile requires native ARM64 KVM')
    stock_bmc = os.environ.get('NICO_LOCAL_DPU_BMC', 'simulated')
    if stock_bmc not in ('simulated', 'stock'):
        raise ValueError('NICO_LOCAL_DPU_BMC must be simulated or stock')
    if stock_bmc == 'stock' and not stock_bfb:
        raise ValueError('the stock DPU BMC requires NICO_LOCAL_BFB_MODE=stock-rshim')
    templates = {role: stack["vms"][f"{PREFIX}-{role}-1"]
                 for role in ("host", "dpu", "host-bmc", "dpu-bmc")}
    device_template = stack["devices"]["mlx5nic-1"]
    power_template = stack["devices"]["board-power-1"]
    stack["vms"] = {name: vm for name, vm in stack["vms"].items()
                    if name in (f"{PREFIX}-nico", f"{PREFIX}-tor")}
    stack["networks"] = {name: network for name, network in stack["networks"].items()
                         if name in (f"{PREFIX}-admin", f"{PREFIX}-oob-underlay", f"{PREFIX}-fabric")}
    tor = stack["vms"][f"{PREFIX}-tor"]
    tor["nics"] = []
    tor.pop("env", None)
    control = stack["vms"][f"{PREFIX}-nico"]
    control["env"]["NICO_LOCAL_HOST_COUNT"] = {"value": str(count)}
    offset = int(os.environ.get("NICO_LOCAL_PORT_OFFSET", "0"))
    for published in control.get("publish", []):
        published["host_port"] += offset
    control["env"]["NICO_LOCAL_HOST_LEASES"]["value"] = ",".join(
        f"02:00:00:{number:02x}:00:02=192.168.49.{number + 4}"
        for number in range(1, count + 1))
    stack["devices"] = {}
    for number in range(1, count + 1):
        for suffix in ("", "b"):
            stack["networks"][f"{PREFIX}-boot-isolated-{number}{suffix}"] = {"mtu": 9216}
        stack["networks"][f"{PREFIX}-host-link-{number}"] = {"mtu": 9000}
        stack["devices"][f"mlx5nic-{number}"] = copy.deepcopy(device_template)
        stack["devices"][f"mlx5nic-{number}"]["parameters"]["mac"] = f"02:00:00:{number:02x}:00:02"
        stack["devices"][f"board-power-{number}"] = copy.deepcopy(power_template)
        for role, template in templates.items():
            vm = copy.deepcopy(template)
            vm["smbios"]["serial"] = {
                "host": f"020000{number:02x}0004", "dpu": f"MT020000{number:02x}0003",
                "host-bmc": str(number), "dpu-bmc": str(number),
            }[role]
            if "power_target" in vm:
                vm["power_target"] = f"{PREFIX}-{role.removesuffix('-bmc')}-{number}"
            for nic in vm["nics"]:
                nic["network"] = (nic["network"]
                                  .replace("-link-1", f"-link-{number}")
                                  .replace("-uplink-1", f"-uplink-{number}")
                                  .replace("-boot-isolated-1", f"-boot-isolated-{number}"))
                mac = nic["mac"].split(":")
                if mac[0] == "02":
                    mac[3] = f"{number:02x}"
                else:
                    mac[5] = f"{int(mac[5], 16) + number - 1:02x}"
                nic["mac"] = ":".join(mac)
            if role == "host" and not native_arm:
                # The EL2/SVE settings and newer ARM firmware are ARM-specific.
                vm.pop("machine_type", None)
                vm["cpu_model"] = "host"
                vm["firmware"] = "host/build/output/host-firmware.fd"
            for device in vm.get("devices", {}).values():
                if "network" in device:
                    device["network"] = device["network"].replace("-uplink-1", f"-uplink-{number}")
                source = device["source"]
                device["source"] = f"{source.rsplit('-', 1)[0]}-{number}"
            if role == "dpu":
                # DOCA OVS needs LSE atomics absent from the default Cortex-A72.
                vm["cpu_model"] = "host" if native_arm else "max"
                vm["accelerator"] = "kvm" if native_arm else "tcg"
                vm["env"]["DPU_FACTORY_MAC"]["value"] = f"02:00:00:{number:02x}:00:02"
            stack["vms"][f"{PREFIX}-{role}-{number}"] = vm
        if stock_bfb:
            source = f'rshim-{number}'
            network = f'{PREFIX}-tmfifo-{number}'
            stack['devices'][source] = {'build': '../../devices/rshim'}
            stack['networks'][network] = {'mtu': 1500}
            bmc = stack['vms'][f'{PREFIX}-dpu-bmc-{number}']
            bmc.setdefault('devices', {})['rshim'] = {
                'source': source, 'port': 'host',
                'pci_address': '0000:08:00.0', 'network': network,
            }
            bmc['env']['NICO_LOCAL_BFB_MODE'] = {'value': 'stock-rshim'}
            bmc['memory_mib'] = 2048
            bmc['machine_type'] = 'virt,iommu=smmuv3'
            dpu = stack['vms'][f'{PREFIX}-dpu-{number}']
            dpu['devices']['rshim'] = {'source': source, 'port': 'chip'}
            dpu['nics'].append({'network': network, 'mac': '02:00:00:00:00:01'})
            dpu['memory_mib'] = max(dpu.get('memory_mib', 0), 16384)
            for role in ('host-bmc', 'dpu-bmc'):
                image = stack['vms'][f'{PREFIX}-{role}-{number}']['image']
                image['tag'] = 'nico-local-dpf/bmc-rshim'
                image['build']['path'] = 'output/bmc-rshim/build'
    if stock_bmc == 'stock':
        root = EXAMPLE.parents[1]
        versions = json.loads((root / 'examples/rshim/stock-bfb.json').read_text())['versions']
        runpy.run_path(str(EXAMPLE / 'stock-bmc-topology.py'))['apply'](stack, count, root, versions)
    for suffix, offset in (("", 0), ("b", 16)):
        for number in range(1, 17):
            stack["networks"][f"{PREFIX}-uplink-{number}{suffix}"] = {"mtu": 9216}
            tor["nics"].append({"network": f"{PREFIX}-uplink-{number}{suffix}",
                                "mac": f"52:54:00:30:00:{number + offset:02x}"})
    tor["nics"].append({"network": f"{PREFIX}-fabric",
                        "mac": "52:54:00:30:00:fe"})
    # The rendered file lives under output/; preserve source-relative paths.
    for device in stack.get("devices", {}).values():
        if "build" in device:
            device["build"] = str(EXAMPLE / device["build"])
    for vm in stack["vms"].values():
        vm["firmware"] = str(EXAMPLE / vm["firmware"])
        image = vm.get("image")
        if isinstance(image, dict) and "build" in image:
            image["build"]["path"] = str(EXAMPLE / image["build"]["path"])
    return stack


if __name__ == "__main__":
    try:
        count = int(os.environ.get("NICO_LOCAL_HOST_COUNT", "2"))
        yaml.safe_dump(render(count), sys.stdout, sort_keys=False)
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"cannot render NICo DPF topology: {error}", file=sys.stderr)
        sys.exit(1)
