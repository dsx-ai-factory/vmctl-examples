#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Print the NVLink rack's NICo site configuration for HOST_COUNT hosts.

library/nico/rms-arm64 appends it to NICo's site configuration. NICo derives
the rack's profile from its rack group: topology RACK_TOPOLOGY, members from
NVIDIA and no power shelves. The rack holds every host's GB200 compute tray
and one switch tray; NICo waits for all of them before it configures the
rack's NVLink fabric through RMS.
"""
import sys

RACK_TOPOLOGY = "nvlocal"
PROFILE = f"{RACK_TOPOLOGY.upper()}_NVIDIA_NO_POWERSHELF"


def site_config(hosts):
    if not 1 <= hosts <= 7:
        raise ValueError(f"host count must be an integer from 1 through 7; got {hosts}")
    capability = f"rack_profiles.{PROFILE}.rack_capabilities"
    return (
        "[rack_validation_config]\n"
        "enabled = false\n"
        "\n"
        f"[rack_profiles.{PROFILE}]\n"
        'product_family = "gb200"\n'
        'rack_hardware_topology = "gb200_nvl72r1_c2g4_topology"\n'
        "\n"
        f"[{capability}.compute]\n"
        'vendor = "NVIDIA"\n'
        f"count = {hosts}\n"
        "\n"
        f"[{capability}.switch]\n"
        'vendor = "NVIDIA"\n'
        "count = 1\n"
        "\n"
        f"[{capability}.power_shelf]\n"
        'vendor = "NVIDIA"\n'
        "count = 0\n"
    )


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError(f"usage: {sys.argv[0]} HOST_COUNT")
        sys.stdout.write(site_config(int(sys.argv[1])))
    except ValueError as error:
        print(f"cannot render the NVLink rack site configuration\n  {error}", file=sys.stderr)
        sys.exit(2)
