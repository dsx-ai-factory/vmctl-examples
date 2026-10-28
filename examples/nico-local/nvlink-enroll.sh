#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Enrolls the NVLink rack before its hosts are registered: the expected rack
# group and rack, then the switch tray. NICo puts a host in a rack only when it
# first creates the host, so enroll.sh registers the hosts with this rack
# afterwards. The switch's BMC and NVOS addresses are static inside NICo's BMC
# underlay segment (render-stack.py); NICo keeps the BMC's factory password.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
. "$example_dir/topology.sh"

members=$(python3 - "$NICO_LOCAL_HOST_COUNT" <<'PYTHON'
import json, sys
count = int(sys.argv[1])
members = [{"type": "Compute", "manufacturer": "NVIDIA", "id": f"compute-{number}"}
           for number in range(1, count + 1)]
members.append({"type": "Switch", "manufacturer": "NVIDIA", "id": "switch-0"})
print(json.dumps({"rack_id": "nico-local-nvlink-rack", "members": members}, separators=(",", ":")))
PYTHON
)

work_dir=$(mktemp -d "${TMPDIR:-/tmp}/nico-local-nvlink-enroll.XXXXXX")
trap 'rm -rf -- "$work_dir"' EXIT
umask 077
cat >"$work_dir/secrets.env" <<SECRETS
SWITCH_BMC_PASSWORD=factory_password
NVOS_PASSWORD=Nvos-Adm1n
RACK_MEMBERS=$members
SECRETS
cat >"$work_dir/enroll.sh" <<'SCRIPT'
add_once() {
  if output=$("$cli" "$@" 2>&1); then
    printf '%s\n' "$output"
    return 0
  fi
  case "$output" in
    *"already exists"*|*AlreadyExists*) printf 'already present: %s\n' "$*" ;;
    *) printf '%s\n' "$output" >&2; return 1 ;;
  esac
}
# The switch BMC's own credentials, which rack maintenance uses.
add_once credential add-bmc --kind=bmc-root --username=root --password="$SWITCH_BMC_PASSWORD" \
  --mac-address=02:72:00:00:00:10
# One rack: every host's GB200 compute tray, one NVIDIA switch tray and no
# power shelves. The topology "nvlocal" derives NVLOCAL_NVIDIA_NO_POWERSHELF.
add_once expected-rack-group add nico-local-nvlink-group NICO_LOCAL_NVLINK nvlocal \
  --rack "$RACK_MEMBERS"
add_once expected-rack add nico-local-nvlink-rack
add_once expected-switch add \
  --bmc-mac-address 02:72:00:00:00:10 \
  --bmc-username root --bmc-password "$SWITCH_BMC_PASSWORD" \
  --switch-serial-number NVLOCAL-SW-0 \
  --nvos-mac-address 02:72:00:00:00:11 \
  --nvos-username admin --nvos-password "$NVOS_PASSWORD" \
  --rack_id nico-local-nvlink-rack \
  --bmc-ip-address 192.168.50.160 \
  --nvos-ip-address 192.168.50.161 \
  --bmc-retain-credentials true
SCRIPT
bash "$example_dir/nico-admin.sh" nvlink-enroll "$work_dir/enroll.sh" "$work_dir/secrets.env"
