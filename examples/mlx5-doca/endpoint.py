#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Set the isolated test address inside a DCA endpoint."""
import argparse
from pathlib import Path
import subprocess
import sys

def run(*args):
    subprocess.run(args, check=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("host", "peer"))
    args = parser.parse_args()
    links = []
    for path in Path("/sys/class/net").iterdir():
        if args.role == "peer":
            if (path / "address").read_text().strip() == "02:dc:a0:00:01:01":
                links.append(path.name)
        else:
            vendor = path / "device/vendor"
            if vendor.exists() and vendor.read_text().strip() == "0x15b3":
                links.append(path.name)
    if len(links) != 1:
        raise ValueError(f"expected one {args.role} data interface; found {links}")
    link = links[0]
    address = "198.18.0.1/24" if args.role == "host" else "198.18.0.2/24"
    run("ip", "link", "set", "dev", link, "up")
    run("ip", "address", "replace", address, "dev", link)
    print(f"DCA endpoint: {args.role} interface={link} address={address}")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"DCA endpoint setup failed\n  problem: {error}", file=sys.stderr)
        sys.exit(1)
