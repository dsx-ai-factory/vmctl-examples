#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
VM_BIN=${VM_BIN:-vm}
test_dir=$(cd -- "$(dirname -- "$0")" && pwd)
check_pair=$(<"$test_dir/check-pair.sh")
expected=auto
if [[ ${1:-} == --expected-slot ]]; then
  case ${2:-} in
    01:00|03:00) expected=$2; shift 2 ;;
    *) echo "usage: $0 [--expected-slot 01:00|03:00] [GUEST ...]" >&2; exit 2 ;;
  esac
fi
for guest in "${@:-nico-local-dpf-dpu-1}"; do
  "$VM_BIN" shell "$guest" -- sudo sh -ceu "$check_pair"'
    printf "NATIVE_DPU_PCI_PASSED\n"
  ' native-pci "$expected"
done
