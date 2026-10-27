#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""The lab's NICo and RMS values, rendered from the pinned upstream values."""
from pathlib import Path
import importlib.util
import os
import subprocess
import tempfile
import tomllib
import unittest

import yaml

TEST = Path(__file__).resolve().parent
BUILD = TEST.parents[1] / "control-plane" / "build"
FIXTURES = TEST / "fixtures"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def topology_environment():
    environment = dict(os.environ, NICO_SKIP_DPF="true")
    for line in (BUILD / "topology.env").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            environment[key] = value
    return environment


class CoreValuesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "core.yaml"
            subprocess.run(
                ["python3", str(BUILD / "prepare-core-values.py"),
                 str(FIXTURES / "nico-core.yaml"), str(output),
                 "localhost:32000/nico", "test-tag", "arm64"],
                env=topology_environment(), check=True)
            cls.values = yaml.safe_load(output.read_text(encoding="utf-8"))
        cls.api = cls.values["nico-api"]
        cls.site = tomllib.loads(cls.api["siteConfig"]["nicoApiSiteConfig"])

    def test_switches_are_managed_through_rms(self):
        self.assertEqual(self.api["componentManager"], {
            "enabled": True,
            "nvSwitchBackend": "rms",
            "computeTrayBackend": "mock",
            "powerShelfBackend": "mock",
        })
        self.assertEqual(self.api["rms"], {"enabled": True})

    def test_nico_has_its_own_nvswitch_client_identity(self):
        client = self.api["nvSwitchTls"]["nicoClient"]
        self.assertTrue(client["enabled"])
        self.assertEqual(client["uris"], ["spiffe://nico.local/nico-system/sa/nico-api"])

    def test_nvlink_monitor_uses_mtls_to_the_switch_identity(self):
        nvlink = self.site["nvlink_config"]
        self.assertTrue(nvlink["enabled"])
        self.assertFalse(nvlink["allow_insecure"])
        self.assertEqual(nvlink["nmx_c_tls_authority"], "nvswitch.nvlink-lab.test")
        for key in ("nmx_c_tls_ca_cert_path", "nmx_c_tls_client_cert_path",
                    "nmx_c_tls_client_key_path"):
            self.assertTrue(nvlink[key].startswith("/var/run/secrets/nvswitch-client/"), key)

    def test_certificates_cover_only_the_simulated_services(self):
        self.assertEqual(self.site["switch_state_controller"]["switch_mtls_services"],
                         ["nvue_api", "scale_up_fabric_manager"])

    def test_rack_profile_matches_the_enrolled_rack_group(self):
        profile = self.site["rack_profiles"]["NVLINKLAB_NVIDIA_NO_POWERSHELF"]
        self.assertEqual(profile["product_family"], "gb200")
        self.assertEqual(profile["rack_hardware_topology"], "gb200_nvl72r1_c2g4_topology")
        counts = {role: capability["count"]
                  for role, capability in profile["rack_capabilities"].items()}
        self.assertEqual(counts, {"compute": 0, "switch": 1, "power_shelf": 0})
        enroll = (TEST.parents[1] / "enroll.sh").read_text(encoding="utf-8")
        self.assertIn("NVLINK_LAB nvlinklab", enroll,
                      "the rack group's topology derives the profile name")
        self.assertFalse(self.site["rack_validation_config"]["enabled"])

    def test_switch_addresses_are_inside_the_underlay_segment(self):
        underlay = self.site["networks"]["nico-local-bmc-underlay"]
        self.assertEqual(underlay["type"], "underlay")
        self.assertEqual(underlay["prefix"], "192.168.50.0/24")


class RmsValuesTest(unittest.TestCase):
    configure = load("configure_values", BUILD / "rms" / "configure-values.py")

    def test_rms_drives_switches_over_mtls_with_vault_material(self):
        source = (FIXTURES / "rms.yaml").read_text(encoding="utf-8")
        values = yaml.safe_load(self.configure.configure(source))
        server = values["apiServer"]
        self.assertFalse(server["insecureSwitch"])
        self.assertEqual(server["defaultSwitchDomain"], "site-wide")
        self.assertEqual(server["switchCertCertificates"],
                         [{"domain": "site-wide", "secret": "rms-switch-cert-material"}])
        self.assertEqual(server["clientTlsCertificates"][0]["secret"], "rms-nmxc-client-certificate")
        self.assertTrue(server["tls"]["enabled"], "upstream API TLS settings are kept")
        self.assertEqual(values["certificates"]["issuerRef"]["name"], "vault-nico-issuer")

    def test_switch_identity_is_the_name_nico_verifies(self):
        core = load("prepare_core_values", BUILD / "prepare-core-values.py")
        self.assertEqual(self.configure.DNS_DOMAIN, core.NVSWITCH_TLS_AUTHORITY)

    def test_applying_twice_is_refused(self):
        once = self.configure.configure((FIXTURES / "rms.yaml").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "already configures switch certificates"):
            self.configure.configure(once)


if __name__ == "__main__":
    unittest.main()
