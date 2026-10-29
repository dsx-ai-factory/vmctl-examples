# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

packer {
  required_version = ">= 1.14.0"
  required_plugins {
    qemu = {
      version = "= 1.1.5"
      source  = "github.com/hashicorp/qemu"
    }
  }
}

# A GB200 compute tray's OS: Ubuntu with the guest side of the simulated GPUs
# (stub driver, Mokka's NVML, NVIDIA's nvidia-smi, the profile hook), installed
# by the device's guest/install.sh. prepare.sh stages the device as
# inputs/nvidia-gpu.
locals {
  vm_name = "nvlink-gpu/compute"
  vm_from = "library/ubuntu-26.04-arm64:latest"
}

variable "vm_ssh_authorized_key" {
  type      = string
  sensitive = true
}

variable "vm_ssh_private_key_file" {
  type      = string
  sensitive = true
}

variable "vm_parent_url" { type = string }
variable "vm_parent_checksum" { type = string }
variable "vm_parent_virtual_size_bytes" { type = string }

source "qemu" "compute" {
  iso_url              = var.vm_parent_url
  iso_checksum         = var.vm_parent_checksum
  disk_image           = true
  qemu_binary          = "qemu-system-aarch64"
  machine_type         = "virt"
  cpu_model            = "host"
  efi_boot             = true
  efi_firmware_code    = "/usr/share/AAVMF/AAVMF_CODE.fd"
  efi_firmware_vars    = "/usr/share/AAVMF/AAVMF_VARS.fd"
  efi_drop_efivars     = true
  headless             = true
  format               = "qcow2"
  use_backing_file     = true
  skip_compaction      = true
  disk_size            = "20G"
  output_directory     = "output/compute"
  vm_name              = "compute.qcow2"
  memory               = 4096
  cpus                 = 4
  ssh_username         = "vm"
  ssh_private_key_file = var.vm_ssh_private_key_file
  ssh_timeout          = "30m"
  shutdown_command     = "sudo shutdown -P now"
  cd_label             = "cidata"
  cd_content = {
    "meta-data" = "instance-id: nvlink-gpu-compute\nlocal-hostname: compute\n"
    "user-data" = <<-CLOUD
      #cloud-config
      users:
        - name: vm
          groups: [adm, sudo]
          shell: /bin/bash
          sudo: ALL=(ALL) NOPASSWD:ALL
          ssh_authorized_keys:
            - ${var.vm_ssh_authorized_key}
      disable_root: true
      ssh_pwauth: false
    CLOUD
  }
}

build {
  sources = ["source.qemu.compute"]

  provisioner "file" {
    source      = "inputs/nvidia-gpu"
    destination = "/tmp/"
  }

  provisioner "shell" {
    inline = [
      "set -eu",
      "sudo cloud-init status --wait",
      "sudo bash /tmp/nvidia-gpu/guest/install.sh /tmp/nvidia-gpu",
      # The in-tree nouveau driver also probes these functions; keep it away,
      # as NVIDIA's driver packages do.
      "echo 'blacklist nouveau' | sudo tee /etc/modprobe.d/vmctl-nvidia-gpu.conf >/dev/null",
      "sudo rm -rf /tmp/nvidia-gpu",
      "sudo cloud-init clean --logs",
      "sudo rm -f /var/lib/dbus/machine-id",
      "sudo truncate -s 0 /etc/machine-id",
    ]
  }
}

locals {
  vm_format     = "qcow2"
  vm_arch       = "aarch64"
  vm_cpus       = "2"
  vm_memory_mib = "2048"
  vm_ssh_user   = "vm"
  vm_probes     = jsonencode({ version = 1, readiness = { provider = "ssh", user = "vm", command = ["sh", "-ceu", "test \"$(nvidia-smi -L | grep -c '^GPU ')\" = 4"], attempts = 100, interval = "5s", timeout = "10s" } })
}
