#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Enrolls the lab's NVLink switch tray with NICo: the credentials site
# exploration needs, then the expected rack group, rack and switch. The
# switch's BMC and NVOS addresses are static, inside NICo's underlay segment,
# and NICo keeps the BMC's factory credentials.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "$0")" && pwd)

work_dir=$(mktemp -d "${TMPDIR:-/tmp}/nvlink-enroll.XXXXXX")
trap 'rm -rf -- "$work_dir"' EXIT
umask 077
cat >"$work_dir/secrets.env" <<'SECRETS'
SITE_BMC_ROOT=nvlink-lab-rotated
SITE_UEFI=nvlink-lab-uefi
SWITCH_BMC_PASSWORD=factory_password
NVOS_PASSWORD=Nvos-Adm1n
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
# Site exploration requires site-wide BMC and UEFI credentials.
add_once credential add-bmc --kind=site-wide-root --username=root --password="$SITE_BMC_ROOT"
add_once credential add-uefi --kind=host --password="$SITE_UEFI"
add_once credential add-uefi --kind=dpu --password="$SITE_UEFI"
# The switch BMC's own credentials, which rack maintenance uses.
add_once credential add-bmc --kind=bmc-root --username=root --password="$SWITCH_BMC_PASSWORD" \
  --mac-address=02:72:01:00:00:10
# One rack holding one NVIDIA switch tray and no power shelves. The topology
# "nvlinklab" derives the site's NVLINKLAB_NVIDIA_NO_POWERSHELF profile.
add_once expected-rack-group add nvlink-lab-group NVLINK_LAB nvlinklab \
  --rack '{"rack_id":"nvlink-lab-rack","members":[{"type":"Compute","manufacturer":"NVIDIA","id":"compute-0"},{"type":"Switch","manufacturer":"NVIDIA","id":"switch-0"}]}'
add_once expected-rack add nvlink-lab-rack
add_once expected-switch add \
  --bmc-mac-address 02:72:01:00:00:10 \
  --bmc-username root --bmc-password "$SWITCH_BMC_PASSWORD" \
  --switch-serial-number NVLAB-SW-0 \
  --nvos-mac-address 02:72:01:00:00:11 \
  --nvos-username admin --nvos-password "$NVOS_PASSWORD" \
  --rack_id nvlink-lab-rack \
  --bmc-ip-address 192.168.50.10 \
  --nvos-ip-address 192.168.50.11 \
  --bmc-retain-credentials true
SCRIPT
bash "$example_dir/nico-admin.sh" enroll "$work_dir/enroll.sh" "$work_dir/secrets.env"
