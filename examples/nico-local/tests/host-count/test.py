# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

EXAMPLE = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("render_stack", EXAMPLE / "render-stack.py")
RENDERER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RENDERER)
PREFIX = "nico-local-dpf"


class HostCountTest(unittest.TestCase):
    def test_switch_ports_are_independent_of_connected_hosts(self):
        initial = RENDERER.render(2)
        expanded = RENDERER.render(7)
        tor = initial["vms"][f"{PREFIX}-tor"]
        self.assertEqual(tor, expanded["vms"][f"{PREFIX}-tor"])
        self.assertEqual(len(tor["nics"]), 33)
        self.assertNotIn("NICO_LOCAL_HOST_COUNT", tor.get("env", {}))
        for nic in tor["nics"]:
            self.assertEqual(initial["networks"][nic["network"]],
                             expanded["networks"][nic["network"]])
        self.assertIn({"network": f"{PREFIX}-uplink-16b", "mac": "52:54:00:30:00:20"}, tor["nics"])

    def test_factory_mac_matches_bmc_expected_host_mac(self):
        for count in (2, 3, 7):
            stack = RENDERER.render(count)
            for number in range(1, count + 1):
                mac = stack["devices"][f"mlx5nic-{number}"]["parameters"]["mac"]
                self.assertEqual(mac, f"02:00:00:{number:02x}:00:02")
                self.assertIn(f"{mac}=192.168.49.{number + 4}",
                              stack["vms"][f"{PREFIX}-nico"]["env"]["NICO_LOCAL_HOST_LEASES"]["value"])

    def test_hosts_have_only_native_network_device(self):
        import runpy
        stacks = [RENDERER.render(count) for count in (2, 3, 7)]
        stacks.append(runpy.run_path(str(EXAMPLE / "render-spark.py"))["render"]())
        for stack in stacks:
            self.assertEqual(stack["version"], "0.6")
            for name, host in stack["vms"].items():
                if name.startswith(f"{PREFIX}-host-") and "-bmc-" not in name:
                    self.assertEqual(host["boot_order"], [{"source": "network"}, {"source": "disk"}], name)
                    self.assertEqual(host["netboot"]["protocols"], ["http"], name)
                    self.assertEqual(host["nics"], [], name)
                    self.assertEqual(host["devices"]["nic"]["port"], "host")

    def test_vmaas_hosts_and_control_plane_capacity(self):
        stack = RENDERER.render(3)
        control = stack["vms"][f"{PREFIX}-nico"]
        self.assertEqual((control["cpus"], control["memory_mib"]), (32, 49152))
        for number in range(1, 4):
            host = stack["vms"][f"{PREFIX}-host-{number}"]
            self.assertEqual((host["cpus"], host["memory_mib"]), (8, 32768))
            self.assertEqual(host["accelerator"], "kvm")
            self.assertEqual(host["machine_type"], "virt,virtualization=on")
            self.assertEqual(host["cpu_model"], "host,sve=off")
            self.assertEqual(host["firmware"], "/opt/qemu-efi-aarch64/QEMU_EFI.fd")
            dpu = stack["vms"][f"{PREFIX}-dpu-{number}"]
            self.assertEqual((dpu["accelerator"], dpu["cpu_model"]), ("kvm", "host"))
            self.assertEqual((dpu["arch"], dpu["cpus"]), ("aarch64", 8))

    def test_each_host_controls_only_its_own_dpu(self):
        for count in (2, 3, 7):
            stack = RENDERER.render(count)
            for number in range(1, count + 1):
                source = f"board-power-{number}"
                self.assertTrue(stack["devices"][source]["build"].endswith("devices/power_reset_controller"))
                bindings = [(name, device) for name, vm in stack["vms"].items()
                            for device in vm.get("devices", {}).values()
                            if device["source"] == source]
                self.assertEqual(len(bindings), 2)
                for role, port, grant in (("host", "host", "observe"), ("dpu", "chip", "ensure_on")):
                    binding = stack["vms"][f"{PREFIX}-{role}-{number}"]["devices"]["board_power"]
                    self.assertEqual(binding, {"source": source, "port": port, "lifecycle": [grant]})
                self.assertEqual(stack["vms"][f"{PREFIX}-host-{number}"]["devices"]["nic"]["source"],
                                 f"mlx5nic-{number}")

    def test_dpu_pfs_match_bluefield_addresses(self):
        for count in (2, 7):
            stack = RENDERER.render(count)
            for number in range(1, count + 1):
                devices = stack["vms"][f"{PREFIX}-dpu-{number}"]["devices"]
                addresses = sorted(d["pci_address"] for d in devices.values() if "pci_address" in d)
                self.assertEqual(addresses, ["0000:03:00.0", "0000:03:00.1"])

    def test_stock_targets_have_isolated_rshim_links(self):
        stack = RENDERER.render(2)
        for number in (1, 2):
            dpu = stack["vms"][f"{PREFIX}-dpu-{number}"]
            bmc = stack["vms"][f"{PREFIX}-dpu-bmc-{number}"]
            self.assertEqual(dpu["image"], "nico-local-dpf/dpu-target")
            self.assertEqual(bmc["devices"]["rshim"]["network"], f"{PREFIX}-tmfifo-{number}")
            self.assertIn({"network": f"{PREFIX}-tmfifo-{number}", "mac": "02:00:00:00:00:01"}, dpu["nics"])

    def test_inventory_and_native_preflight(self):
        for count in (2, 3, 4, 7):
            with self.subTest(count=count):
                stack = RENDERER.render(count)
                self.assertEqual(len(stack["vms"]), 2 + 4 * count)
                self.assertEqual(len(stack["networks"]), 35 + 4 * count)
                nics = [nic for vm in stack["vms"].values() for nic in vm["nics"]]
                self.assertEqual(len(nics), len({(nic["network"], nic["mac"]) for nic in nics}))
                self.assertTrue(all(nic["network"] in stack["networks"] for nic in nics))
                control = stack["vms"][f"{PREFIX}-nico"]
                leases = control["env"]["NICO_LOCAL_HOST_LEASES"]["value"].split(",")
                self.assertEqual(len(leases), count)
                for number in range(1, count + 1):
                    self.assertEqual(stack["vms"][f"{PREFIX}-host-bmc-{number}"]["power_target"],
                                     f"{PREFIX}-host-{number}")
                    self.assertEqual(stack["vms"][f"{PREFIX}-dpu-bmc-{number}"]["power_target"], f"{PREFIX}-dpu-{number}")
                    self.assertEqual(leases[number - 1], f"02:00:00:{number:02x}:00:02=192.168.49.{number + 4}")
                state = {"machines": [{"name": name, "nics": [
                    {"slot": slot, "network_name": nic["network"]}
                    for slot, nic in enumerate(vm["nics"])]}
                    for name, vm in stack["vms"].items()]}
                for machine in state["machines"]:
                    machine["devices"] = []
                    for name, device in stack["vms"][machine["name"]].get("devices", {}).items():
                        if "network" not in device:
                            continue
                        port = device["port"]
                        machine["nics"].append({"native_device": name, "network_name": device["network"]})
                        machine["devices"].append({"name": name, "port": port,
                                                   "descriptor": {"ports": {port: {"network": True}}}})
                args = ["jq", "-e", "--argjson", "count", str(count),
                        "--argjson", "allow_empty", "false", "-f",
                        str(EXAMPLE / "dpu/build/native-stack.jq")]
                self.assertEqual(subprocess.run(args, input=json.dumps(state), text=True,
                                                capture_output=True).returncode, 0)

    def test_runtime_memory_is_independent_of_build_defaults(self):
        for count in (2, 3, 4, 7):
            with self.subTest(count=count):
                vms = RENDERER.render(count)["vms"]
                self.assertEqual(vms[f"{PREFIX}-nico"].get("memory_mib"), 49152)
                for number in range(1, count + 1):
                    self.assertGreaterEqual(vms[f"{PREFIX}-host-{number}"].get("memory_mib"), 8192,
                                            "Scout loader and its RAM root filesystem need at least 8 GiB")
                    self.assertEqual(vms[f"{PREFIX}-dpu-{number}"].get("memory_mib"), 16384)

    def test_frr_peers_and_health_follow_count(self):
        for count in (2, 3, 4, 7, 16):
            with self.subTest(count=count):
                command = ["awk", "-v", f"count={count}", "-f", str(EXAMPLE / "fabric/build/peers.awk")]
                config = subprocess.check_output(command + [str(EXAMPLE / "fabric/build/frr.conf")], text=True)
                peers = [line for line in config.splitlines() if line.startswith(" neighbor dpu")]
                self.assertEqual(len(peers), count * 2)
                self.assertIn(f" neighbor dpu{count}b interface peer-group DPUS", peers)
                self.assertEqual(subprocess.check_output(command, input=config, text=True), config)
                self.assertIn("neighbor DPUS attribute-unchanged next-hop", config)
                dpus = {"items": [{"metadata": {"name": f"dpu-{n}", "generation": 1}, "spec": {"dpuDeviceName": f"device-{n}"}, "status": {
                    "phase": "Ready", "observedGeneration": 1, "operationalConditions": [
                        {"type": condition, "status": "True"} for condition in ("OperationalReady", "NodeProblemsReady")]}}
                    for n in range(count)]}
                nodes = {"items": [{"metadata": {"name": f"dpu-{n}"}, "status": {
                    "nodeInfo": {"bootID": f"boot-{n}"}, "conditions": [{"type": "Ready", "status": "True"}],
                    "addresses": [{"type": "InternalIP", "address": f"192.168.50.{n + 5}"}]}}
                    for n in range(count)]}
                ds = {"items": [{"metadata": {"generation": 1}, "spec": {"template": {"spec": {
                    "containers": [{"image": "ovs"}]}}}, "status": {"observedGeneration": 1,
                    "desiredNumberScheduled": count, "updatedNumberScheduled": count,
                    "numberReady": count, "numberAvailable": count}}]}
                serials = [f"MT020000{n + 1:02d}0003" for n in range(count)]
                devices = {"items": [{"metadata": {"name": f"device-{n}"},
                                      "spec": {"serialNumber": serial}}
                                     for n, serial in enumerate(serials)]}
                command = ["jq", "-se", "--arg", "image", "ovs", "--argjson", "expected", json.dumps(serials),
                           "-f", str(EXAMPLE / "dpu/build/health-ready.jq")]
                healthy = "\n".join(json.dumps(value) for value in (dpus, nodes, ds, devices))
                self.assertEqual(subprocess.run(command, input=healthy, text=True, capture_output=True).returncode, 0)
                ds["items"][0]["status"]["numberReady"] -= 1
                unhealthy = "\n".join(json.dumps(value) for value in (dpus, nodes, ds, devices))
                self.assertNotEqual(subprocess.run(command, input=unhealthy, text=True, capture_output=True).returncode, 0)


    def test_saved_count_and_invalid_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "output").mkdir()
            env = dict(os.environ)
            env.pop("NICO_LOCAL_HOST_COUNT", None)
            command = ["sh", "-ec", 'example_dir=$1; . "$2"; printf "%s" "$NICO_LOCAL_HOST_COUNT"',
                       "topology-test", directory, str(EXAMPLE / "topology.sh")]
            self.assertEqual(subprocess.check_output(command, env=env, text=True), "2")
            env["NICO_LOCAL_HOST_COUNT"] = "8"
            self.assertNotEqual(subprocess.run(command, env=env, capture_output=True).returncode, 0)
            env.pop("NICO_LOCAL_HOST_COUNT")
            # Management helpers must still accept an existing eight-host stack.
            (root / "output/stack.yaml").write_text("vms:\n" + "".join(
                f"  nico-local-dpf-host-{number}:\n" for number in range(1, 9)))
            self.assertEqual(subprocess.check_output(command, env=env, text=True), "8")
            (root / "output/stack.yaml").write_text(yaml.safe_dump(RENDERER.render(4), sort_keys=False))
            self.assertEqual(subprocess.check_output(command, env=env, text=True), "4")
            for invalid in ("0", "1", "9", "two", "2"):
                env["NICO_LOCAL_HOST_COUNT"] = invalid
                self.assertNotEqual(subprocess.run(command, env=env, capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
