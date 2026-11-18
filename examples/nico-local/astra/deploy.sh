#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
# Run on the VM host from the composed source workspace.
set -euo pipefail
replace=false
case ${1:-} in --replace) replace=true; shift;; esac
[[ $# == 0 ]] || { echo 'usage: astra/deploy.sh [--replace]' >&2; exit 2; }
here=$(cd -- "$(dirname -- "$0")" && pwd)
example=$(cd -- "$here/.." && pwd)
wait_guest() {
  local machine=$1 deadline=$((SECONDS + $2))
  shift 2
  until vm shell "$machine" -- "$@"; do
    (( SECONDS < deadline )) || { echo "$machine did not become ready" >&2; return 1; }
    sleep 5
  done
}
# Resolve/build every image and device before replacing a deployment.
python3 "$here/stage-devices.py"
namespace=nvcr.io/0494871591892252/devtech-core
vm devices build --tag "$namespace/bf4:mr43-hws-capacity-e2e" "$here/output/devices/bf4/cmd/bf4"
vm devices build --tag "$namespace/connectx9:mr43-embedded-dpa-e2e" "$here/output/devices/connectx9/cmd/connectx9"
vm stack -f "$here/vm.yaml" validate
vm stack -f "$here/vm.yaml" build
if [[ $replace == true ]]; then
  vm stack down --force --remove-orphans --volumes nico-local-dpf
  vm stack down --force --remove-orphans --volumes nico-astra-fabric
fi
vm stack -f "$here/vm.yaml" up
for half in 0 1; do
  wait_guest "nico-astra-fabric-$half" 300 true
  vm cp "$here/configure-fabric.py" "nico-astra-fabric-$half:/tmp/nico-configure-fabric.py"
  vm shell "nico-astra-fabric-$half" -- sudo python3 /tmp/nico-configure-fabric.py "$half"
  vm shell "nico-astra-fabric-$half" -- rm /tmp/nico-configure-fabric.py
done
wait_guest nico-local-dpf-tor 300 sudo systemctl is-active --quiet nico-local-fabric.service
wait_guest nico-local-dpf-nico 1200 test -f /run/vm-nico-control-plane-ready
vm cp "$here/isolate-controller-underlays.py" nico-local-dpf-nico:/tmp/nico-astra-isolate-underlays.py
vm shell nico-local-dpf-nico -- sudo python3 /tmp/nico-astra-isolate-underlays.py --install
export NICO_LOCAL_HOST_COUNT=2 NICO_LOCAL_PORT_OFFSET=10000 NICO_LOCAL_NVLINK=true
export NICO_LOCAL_STACK_FILE="$here/vm.yaml"
python3 "$example/configure-service-uplink.py"
python3 "$example/configure-routed-pxe.py"
python3 "$example/configure-service-bgp.py"
python3 "$example/verify-service-bgp.py"
bash "$example/start-power-controller.sh"
printf 'ASTRA stack deployed. Enroll expected machines with placement-nics.json before tenant creation.\n'
