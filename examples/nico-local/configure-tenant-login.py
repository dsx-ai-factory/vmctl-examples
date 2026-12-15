#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Configure the example tenant OS's cloud-init data before instance allocation."""
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import Request, urlopen

import yaml


def authorize(user_data, public_key):
    header, _, body = (user_data or "#cloud-config\n{}").partition("\n")
    if header.strip() != "#cloud-config":
        raise ValueError("expected #cloud-config in the tenant OS definition")
    config = yaml.safe_load(body) or {}
    users = config.setdefault("users", ["default"])
    user = next((u for u in users if isinstance(u, dict) and u.get("name") == "vm"), None)
    if user is None:
        user = {"name": "vm"}
        users.append(user)
    keys = user.setdefault("ssh_authorized_keys", [])
    kind, blob, *_ = public_key.split()
    key = f"{kind} {blob} nico-local-dpf-stack"
    updated = [k for k in keys if not k.endswith(" nico-local-dpf-stack")]
    if not any(k.split()[:2] == [kind, blob] for k in updated):
        updated.append(key)
    if updated == keys:
        return user_data
    user["ssh_authorized_keys"] = updated
    return "#cloud-config\n" + yaml.safe_dump(config, sort_keys=False)


def main(api):
    public_key = subprocess.check_output(
        [os.environ.get("VM_BIN", "vm"), "stack", "identity", "--public", "nico-local-dpf"],
        text=True).strip()
    subprocess.run(["ssh-keygen", "-lf", "-"], input=public_key + "\n", text=True,
                   stdout=subprocess.DEVNULL, check=True)
    token = subprocess.check_output([Path(__file__).with_name("get-token.sh")], text=True).strip()

    def request(path, payload=None):
        req = Request(api + path, method="GET" if payload is None else "PATCH",
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                      data=None if payload is None else json.dumps(payload).encode())
        with urlopen(req, timeout=30) as response:
            return json.load(response)

    images = request("/operating-system?pageSize=100")
    targets = [image for image in images if image["name"] == "nico-local-ubuntu" and image["type"] == "Image"]
    if len(targets) != 1:
        raise ValueError("expected one nico-local-ubuntu tenant image")
    path = "/operating-system/" + targets[0]["id"]
    original = request(path).get("userData")
    desired = authorize(original, public_key)
    if desired != original:
        request(path, {"userData": desired})
    print("Configured the stack public key for the tenant OS vm user")


if __name__ == "__main__":
    main(sys.argv[1])
