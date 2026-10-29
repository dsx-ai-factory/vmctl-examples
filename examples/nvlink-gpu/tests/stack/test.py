# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""The lab's switch inventory describes exactly the GPU trays it cables."""
import hashlib
import json
from pathlib import Path
import unittest

import yaml

STACK = yaml.safe_load((Path(__file__).resolve().parents[2] / "vm.yaml").read_text())


def fabric_guid(tray, index):
    """The fabric GUID devices/nvidia_gpu gives the GPU at index of a tray:
    the FNV-64a hash of a UUID derived from the tray's place in its rack."""
    digest = hashlib.sha256(
        f"vmctl nvidia_gpu\x00{tray['chassis_serial']}\x00{tray['slot_number']}"
        f"\x00{tray['tray_index']}\x00{tray['host_id']}\x00{index}".encode()).digest()
    uuid = "GPU-" + "-".join(digest[a:b].hex() for a, b in ((0, 4), (4, 6), (6, 8), (8, 10), (10, 16)))
    value = 0xcbf29ce484222325
    for byte in uuid.encode():
        value = ((value ^ byte) * 0x100000001b3) % (1 << 64)
    return value


class StackTest(unittest.TestCase):
    def setUp(self):
        self.switch = STACK["vms"]["nvswitch"]
        self.inventory = json.loads(self.switch["env"]["NVSWITCH_INVENTORY_JSON"]["value"])
        self.switch_nics = {nic["network"]: nic["mac"] for nic in self.switch["nics"]}

    def test_fabric_guid_matches_the_gpu_device(self):
        # devices/nvidia_gpu/tests/fabric pins these from the device itself.
        tray = {"chassis_serial": "NVFABTEST0001", "slot_number": 1, "tray_index": 0, "host_id": 1}
        self.assertEqual(fabric_guid(tray, 0), 0x75982e725779aa60)

    def test_inventory_lists_every_tray_gpu_with_its_link(self):
        nodes = {node["slot_number"]: node for node in self.inventory["compute_nodes"]}
        for number in (1, 2):
            parameters = STACK["devices"][f"tray-{number}"]["parameters"]
            tray = {key: value if key == "chassis_serial" else int(value)
                    for key, value in parameters.items()}
            node = nodes[tray["slot_number"]]
            self.assertEqual({key: node[key] for key in tray}, tray)
            bindings = STACK["vms"][f"compute-{number}"]["devices"]
            for index in range(4):
                with self.subTest(tray=number, gpu=index):
                    gpu = node["gpus"][index]
                    binding = bindings[f"gpu{index}"]
                    self.assertEqual(binding["source"], f"tray-{number}")
                    self.assertEqual(gpu["module_id"], index + 1)
                    self.assertEqual(int(gpu["uid"], 16), fabric_guid(tray, index))
                    self.assertEqual(self.switch_nics[binding["network"]], gpu["link_mac"])

    def test_rack_identity_fits_the_gpus(self):
        serial = self.switch["env"]["NVSWITCH_CHASSIS_SERIAL"]["value"]
        self.assertLessEqual(len(serial), 13)
        for node in self.inventory["compute_nodes"]:
            self.assertEqual(node["chassis_serial"], serial)

    def test_every_link_is_its_own_network(self):
        networks = [binding["network"] for number in (1, 2)
                    for binding in STACK["vms"][f"compute-{number}"]["devices"].values()]
        self.assertEqual(len(set(networks)), 8)
        self.assertEqual(set(networks), set(STACK["networks"]))
        self.assertLessEqual(len(self.switch["nics"]), self.switch["max_nic_slots"])


if __name__ == "__main__":
    unittest.main()
