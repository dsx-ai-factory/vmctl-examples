# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT

locals {
  vm_arch       = "aarch64"
  vm_format     = "qcow2"
  vm_cpus       = "2"
  vm_memory_mib = "1024"
}

source "file" "bmc_flash" {
  source = "inputs/flash.qcow2"
  target = "output/flash.qcow2"
}

build {
  sources = ["source.file.bmc_flash"]
}
