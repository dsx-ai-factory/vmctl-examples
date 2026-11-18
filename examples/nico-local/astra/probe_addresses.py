# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Read the existing tenant addresses; never configure guest networking."""
from ipaddress import IPv4Address, IPv4Network

SUBNETS = (128, 136, 129, 137, 130, 138, 131, 139)

def rail_addresses(node, rows):
    result = {}
    for board, subnet in enumerate(SUBNETS):
        mac = f"02:60:{node:02x}:{board:02x}:00:10"
        matches = [row for row in rows if row.get("address", "").lower() == mac]
        if len(matches) != 1:
            raise ValueError(f"host {node} rail {board}: expected one interface for {mac}")
        row = matches[0]
        network = IPv4Network(f"10.{subnet}.0.0/16")
        addresses = [a["local"] for a in row.get("addr_info", [])
                     if a.get("family") == "inet" and a.get("scope") == "global"
                     and IPv4Address(a["local"]) in network
                     and not {"tentative", "dadfailed"}.intersection(a.get("flags", []))]
        if len(addresses) != 1:
            raise ValueError(f"host {node} rail {board}: expected one address in {network}, found {addresses}")
        result[board] = {"interface": row["ifname"], "address": addresses[0], "mac": mac}
    return result
