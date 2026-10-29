#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Expand the checked-in two-host topology without changing the stack schema."""
import copy
import hashlib
import json
import os
from pathlib import Path
import platform
import sys

import yaml

EXAMPLE = Path(__file__).resolve().parent
PREFIX = "nico-local-dpf"
# Every simulated GB200 tray is in one rack, which NVLink-enabled stacks share
# with one NVLink switch tray. GPUs report at most 13 characters.
CHASSIS_SERIAL = "NVLOCALRACK01"
# The switch tray and its BMC on NICo's BMC underlay segment, above the
# addresses NICo hands out by DHCP; NICo preallocates both at enrollment.
NVSWITCH_BMC_MAC = "02:72:00:00:00:10"
NVSWITCH_BMC_ADDRESS = "192.168.50.160/24"
NVOS_MGMT_MAC = "02:72:00:00:00:11"
NVOS_MGMT_ADDRESS = "192.168.50.161/24"
NVSWITCH_SLOT = 19


def gpu_hosts(count):
    """Host numbers that receive a simulated GB200 tray, from NICO_LOCAL_GPU_HOSTS."""
    value = os.environ.get("NICO_LOCAL_GPU_HOSTS", "").strip()
    if not value:
        return []
    numbers = []
    for item in value.split(","):
        if not item.strip().isdigit() or not 1 <= int(item) <= count:
            raise ValueError(
                f"NICO_LOCAL_GPU_HOSTS must list host numbers from 1 through {count}, "
                f"separated by commas; got {value!r}")
        numbers.append(int(item))
    return sorted(set(numbers))


def nvlink_enabled():
    """Whether NICO_LOCAL_NVLINK cables the GPU trays to an NVLink switch tray."""
    value = os.environ.get("NICO_LOCAL_NVLINK", "false")
    if value not in ("true", "false"):
        raise ValueError(f"NICO_LOCAL_NVLINK must be true or false; got {value!r}")
    return value == "true"


def tray_parameters(number):
    return {"chassis_serial": CHASSIS_SERIAL, "slot_number": number,
            "tray_index": number - 1, "host_id": 1}


def gpu_fabric_guid(tray, index):
    """The fabric GUID devices/nvidia_gpu gives the GPU at index of a tray:
    the FNV-64a hash of a UUID derived from the tray's place in its rack."""
    sum_ = hashlib.sha256(
        f"vmctl nvidia_gpu\x00{tray['chassis_serial']}\x00{tray['slot_number']}"
        f"\x00{tray['tray_index']}\x00{tray['host_id']}\x00{index}".encode()).digest()
    uuid = "GPU-" + "-".join(sum_[a:b].hex() for a, b in ((0, 4), (4, 6), (6, 8), (8, 10), (10, 16)))
    value = 0xcbf29ce484222325
    for byte in uuid.encode():
        value = ((value ^ byte) * 0x100000001b3) % (1 << 64)
    return value


def nvlink_network(number, module):
    return f"{PREFIX}-nvl-{number}-{module}"


def nvlink_switch_mac(number, module):
    """The switch NIC cabled to a GPU's own NVLink."""
    return f"02:72:00:{number:02x}:{module:02x}:01"


def add_gpu_tray(stack, number, nvlink=False):
    """Attach the four GPUs of a simulated GB200 compute tray to a host; with
    NVLink, each GPU's uplink is its own network to the switch tray."""
    source = f"gpu-tray-{number}"
    stack["devices"][source] = {
        "build": "../../devices/nvidia_gpu",
        "parameters": {key: str(value) for key, value in tray_parameters(number).items()},
    }
    host = stack["vms"][f"{PREFIX}-host-{number}"]
    # Bindings take PCI slots in name order; these sort after the host's
    # existing bindings, so its NIC keeps its slot.
    for gpu in range(4):
        binding = {"source": source, "port": f"gpu{gpu}"}
        if nvlink:
            binding["network"] = nvlink_network(number, gpu + 1)
            stack["networks"][binding["network"]] = {"mtu": 1500}
        host["devices"][f"tray_gpu{gpu}"] = binding


def nvlink_inventory(numbers):
    """The switch tray's NVLink domain: every GPU tray, its GPUs and cabling."""
    nodes = []
    for number in numbers:
        tray = tray_parameters(number)
        nodes.append({**tray, "gpus": [
            {"uid": f"0x{gpu_fabric_guid(tray, index):016x}", "module_id": index + 1,
             "link_mac": nvlink_switch_mac(number, index + 1)}
            for index in range(4)]})
    return {"compute_nodes": nodes}


def add_nvlink_switch(stack, numbers):
    """The rack's NVLink switch tray (simulated NVOS) and its BMC."""
    firmware = "/usr/share/qemu-efi-aarch64/QEMU_EFI.fd"
    nics = [{"network": f"{PREFIX}-oob-underlay", "mac": NVOS_MGMT_MAC}]
    for number in numbers:
        for module in range(1, 5):
            nics.append({"network": nvlink_network(number, module),
                         "mac": nvlink_switch_mac(number, module)})
    stack["vms"][f"{PREFIX}-nvswitch"] = {
        "image": "library/nvswitch-arm64:latest",
        "arch": "aarch64",
        "accelerator": "kvm",
        "cpu_model": "host",
        "firmware": firmware,
        "max_nic_slots": len(nics),
        "nics": nics,
        "env": {
            "NVSWITCH_CHASSIS_SERIAL": {"value": CHASSIS_SERIAL},
            "NVSWITCH_SERIAL": {"value": "NVLOCAL-SW-0"},
            "NVSWITCH_SLOT_NUMBER": {"value": str(NVSWITCH_SLOT)},
            "NVSWITCH_TRAY_INDEX": {"value": "0"},
            "NVSWITCH_INVENTORY_JSON": {"value": json.dumps(nvlink_inventory(numbers),
                                                            separators=(",", ":"))},
            "NVOS_ADMIN_PASSWORD": {"value": "Nvos-Adm1n"},
            "NVOS_MGMT_MAC": {"value": NVOS_MGMT_MAC},
            "NVOS_MGMT_ADDRESS": {"value": NVOS_MGMT_ADDRESS},
            "NVOS_MGMT_GATEWAY": {"value": "192.168.50.250"},
        },
        "wait_ready": True,
        "ready_timeout": "10m",
    }
    stack["vms"][f"{PREFIX}-nvswitch-bmc"] = {
        "image": f"{PREFIX}/nvswitch-bmc:latest",
        "arch": "aarch64",
        "accelerator": "kvm",
        "cpu_model": "host",
        "firmware": firmware,
        "power_target": f"{PREFIX}-nvswitch",
        "depends_on": [f"{PREFIX}-nvswitch"],
        "nics": [{"network": f"{PREFIX}-oob-underlay", "mac": NVSWITCH_BMC_MAC}],
        "env": {
            "BMC_HARDWARE_PROFILE": {"value": "nvidia_switch_nd5200_ld"},
            "BMC_MACHINE_ROLE": {"value": "host"},
            "BMC_INSTANCE_INDEX": {"value": str(NVSWITCH_SLOT)},
            "BMC_DPU_COUNT": {"value": "0"},
            "BMC_MGMT_MAC": {"value": NVSWITCH_BMC_MAC},
            "BMC_MGMT_ADDRESS": {"value": NVSWITCH_BMC_ADDRESS},
        },
        "wait_ready": True,
        "ready_timeout": "20m",
    }
    # NICo manages the switch through the Rack Management Service.
    stack["vms"][f"{PREFIX}-nico"]["image"] = f"{PREFIX}/control-plane-nvlink:latest"


def render(count, native_arm=None, stock_bfb=None):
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
    tor["max_nic_slots"] = 33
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
    for suffix, offset in (("", 0), ("b", 16)):
        for number in range(1, 17):
            stack["networks"][f"{PREFIX}-uplink-{number}{suffix}"] = {"mtu": 9216}
            tor["nics"].append({"network": f"{PREFIX}-uplink-{number}{suffix}",
                                "mac": f"52:54:00:30:00:{number + offset:02x}"})
    tor["nics"].append({"network": f"{PREFIX}-fabric",
                        "mac": "52:54:00:30:00:fe"})
    nvlink = nvlink_enabled()
    numbers = gpu_hosts(count)
    if nvlink and numbers != list(range(1, count + 1)):
        raise ValueError("NICO_LOCAL_NVLINK puts every host in the NVLink rack; "
                         f"set NICO_LOCAL_GPU_HOSTS to all {count} hosts")
    for number in numbers:
        add_gpu_tray(stack, number, nvlink)
    if nvlink:
        add_nvlink_switch(stack, numbers)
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
