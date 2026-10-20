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

locals {
  vm_from = "library/dpu:latest"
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

variable "vm_accelerator" {
  type    = string
  default = "tcg"
  validation {
    condition     = contains(["kvm", "tcg"], var.vm_accelerator)
    error_message = "VM accelerator must be kvm or tcg."
  }
}

variable "vm_cpu_model" {
  type    = string
  default = "cortex-a72"
}

source "qemu" "dpu" {
  iso_url              = var.vm_parent_url
  iso_checksum         = var.vm_parent_checksum
  disk_image           = true
  qemu_binary          = "qemu-system-aarch64"
  accelerator          = var.vm_accelerator
  machine_type         = "virt"
  cpu_model            = var.vm_cpu_model
  efi_boot             = true
  efi_firmware_code    = "/usr/share/AAVMF/AAVMF_CODE.fd"
  efi_firmware_vars    = "/usr/share/AAVMF/AAVMF_VARS.fd"
  efi_drop_efivars     = true
  qemuargs             = [["-serial", "file:/tmp/vm-nico-local-dpf-dpu-serial.log"]]
  headless             = true
  format               = "qcow2"
  use_backing_file     = true
  skip_compaction      = true
  disk_size            = "32G"
  output_directory     = "output/dpu"
  vm_name              = "dpu.qcow2"
  memory               = 4096
  cpus                 = 4
  ssh_username         = "vm"
  ssh_private_key_file = var.vm_ssh_private_key_file
  ssh_timeout          = "30m"
  shutdown_command     = "sudo shutdown -P now"
  cd_label             = "cidata"
  cd_content = {
    "meta-data" = "instance-id: vm-dpu\nlocal-hostname: dpu\n"
    "user-data" = <<-CLOUD
      #cloud-config
      # Serialize package management during this build boot only. cloud-init's
      # network stage runs before apt-daily's network-online dependency.
      bootcmd:
        - |
          systemctl mask --runtime apt-daily.service apt-daily-upgrade.service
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
  sources = ["source.qemu.dpu"]

  provisioner "file" {
    destination = "/tmp/nico-local-defaults"
    content     = <<-ENVIRONMENT
      DPU_CONTROL_MODE='dpf'
      NICO_CORE_API='https://carbide-api.forge:1079'
      NICO_KUBERNETES_SERVICE_CIDR='10.96.0.0/12'
      NICO_BOOTSTRAP_SERVICE_CIDR='192.168.51.0/24'
      NICO_BOOTSTRAP_SERVICE_GATEWAY='192.168.50.250'
    ENVIRONMENT
  }

  provisioner "file" {
    destination = "/tmp/vm-first-boot"
    content     = <<-SCRIPT
      #!/bin/sh
      set -eu
      exec /usr/local/libexec/vm-dpu-first-boot
    SCRIPT
  }

  provisioner "file" {
    source      = "01-nico-local-debug.conf"
    destination = "/tmp/01-nico-local-debug.conf"
  }

  provisioner "shell" {
    inline = [
      "test \"$(cat /usr/share/vm/dpu-runtime)\" = native-v1",
      "sudo cloud-init status --wait",
      "echo 'network: {config: disabled}' | sudo tee /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg >/dev/null",
      "sudo rm -f /etc/netplan/50-cloud-init.yaml",
      "sudo install -m 0644 /tmp/nico-local-defaults /etc/vm/nico-local-defaults",
      "sudo install -m 0755 /tmp/vm-first-boot /usr/local/libexec/vm-first-boot",
      "sudo install -m 0644 /tmp/01-nico-local-debug.conf /etc/ssh/sshd_config.d/01-nico-local-debug.conf",
      "sudo usermod --password '$6$nico-local$xo3fngUjtfH1By4rOXECl3eVlIFd49XBnm.Qc7C8RsVgshrKLJLFwbfttzDR7Pf.sj/3oDG8c0msYdILHp/a/0' vm",
      "sudo cloud-init clean --logs",
      "sudo rm -f /var/lib/dbus/machine-id",
      "sudo truncate -s 0 /etc/machine-id"
    ]
  }

}

locals {
  vm_format     = "qcow2"
  vm_arch       = "aarch64"
  vm_cpus       = "4"
  vm_memory_mib = "8192"
  vm_ssh_user   = "vm"
  vm_probes     = jsonencode({ version = 1, readiness = { provider = "ssh", user = "vm", command = ["sh", "-ceu", "systemctl is-active --quiet containerd.service; systemctl is-active --quiet nico-local-native-network.service; systemctl is-active --quiet nico-local-dpf-media-seed.service; ip -4 -o address show dev oob_net0 scope global | grep -q ."], attempts = 100, interval = "2s", timeout = "3s" } })
}
