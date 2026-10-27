#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Add the lab's switch mTLS settings to NICo's rack-manager Helm values.

RMS drives switches over mutual TLS. cert-manager issues, from NICo's Vault
issuer, the identity RMS installs on switches (named for DNS_DOMAIN, the
server name RMS and NICo present to every switch) and RMS's client identity.
"""
from pathlib import Path
import sys

DNS_DOMAIN = "nvswitch.nvlink-lab.test"
ANCHOR = "apiServer:\n"
SETTINGS = (
    "apiServer:\n"
    "  # NVLink switch lab: drive switches over mTLS with Vault-issued material.\n"
    "  insecureSwitch: false\n"
    f"  dnsDomain: {DNS_DOMAIN}\n"
    "  defaultSwitchDomain: site-wide\n"
    "  switchCertCertificates:\n"
    "    - domain: site-wide\n"
    "      secret: rms-switch-cert-material\n"
    "  clientTlsCertificates:\n"
    "    - domain: site-wide\n"
    "      secret: rms-nmxc-client-certificate\n"
    "      # Switches check only that RMS's certificate chains to the site CA.\n"
    "      certificate:\n"
    "        dnsNames:\n"
    "          - rms-api-server.rack-manager.svc.cluster.local\n"
)


def configure(text):
    if text.count(ANCHOR) != 1:
        raise ValueError("expected exactly one top-level apiServer block in rms.yaml")
    if "switchCertCertificates" in text:
        raise ValueError("rms.yaml already configures switch certificates")
    return text.replace(ANCHOR, SETTINGS, 1)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} RMS_VALUES")
    path = Path(sys.argv[1])
    try:
        path.write_text(configure(path.read_text(encoding="utf-8")), encoding="utf-8")
    except (OSError, ValueError) as error:
        sys.exit(f"cannot configure rack-manager values\n  values path: {path}\n  system error: {error}")
