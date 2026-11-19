# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
packer {
  required_version = ">= 1.14.0"
  required_plugins {
    qemu = {
      version = "= 1.1.5"
      source = "github.com/hashicorp/qemu"
    }
  }
}
locals {
  vm_name = "nico-astra-controller"
  vm_from = "nvcr.io/0494871591892252/devtech-core/nico-astra-rms:local"
}
variable "vm_ssh_authorized_key" {
  type = string
  sensitive = true
}
variable "vm_ssh_private_key_file" {
  type = string
  sensitive = true
}
variable "vm_parent_url" { type = string }
variable "vm_parent_checksum" { type = string }
variable "vm_parent_virtual_size_bytes" { type = string }
source "qemu" "astra" {
  iso_url = var.vm_parent_url
  iso_checksum = var.vm_parent_checksum
  disk_image = true
  qemu_binary = "qemu-system-aarch64"
  machine_type = "virt"
  cpu_model = "host"
  efi_boot = true
  efi_firmware_code = "/usr/share/AAVMF/AAVMF_CODE.fd"
  efi_firmware_vars = "/usr/share/AAVMF/AAVMF_VARS.fd"
  efi_drop_efivars = true
  headless = true
  format = "qcow2"
  use_backing_file = true
  skip_compaction = true
  disk_size = "220G"
  output_directory = "output/astra"
  vm_name = "astra.qcow2"
  memory = 32768
  cpus = 16
  ssh_username = "vm"
  ssh_private_key_file = var.vm_ssh_private_key_file
  ssh_timeout = "45m"
  shutdown_command = "sudo shutdown -P now"
  cd_label = "cidata"
  cd_content = {
    "meta-data" = "instance-id: vm-nico-astra-build\nlocal-hostname: nico-control-plane\n"
    "user-data" = <<-CLOUD
      #cloud-config
      users:
        - name: vm
          groups: [adm, sudo]
          shell: /bin/bash
          sudo: ALL=(ALL) NOPASSWD:ALL
          ssh_authorized_keys:
            - ${var.vm_ssh_authorized_key}
      write_files:
        - path: /etc/vm/environment
          permissions: '0600'
          content: |
            NICO_CONFIGURE_RUNTIME=false
      disable_root: true
      ssh_pwauth: false
    CLOUD
  }
}
build {
  sources = ["source.qemu.astra"]
  provisioner "file" {
    source = "inputs"
    destination = "/tmp/astra-build"
  }
  provisioner "shell" {
    execute_command = "chmod +x '{{ .Path }}'; sudo -E '{{ .Path }}'"
    script = "provision-final.sh"
  }
  provisioner "file" {
    direction = "download"
    source = "/usr/share/nico-astra/media/@@ASTRA_INSTALLER@@"
    destination = "output/installer-media/@@ASTRA_INSTALLER@@"
  }
  provisioner "file" {
    direction = "download"
    source = "/usr/share/nico-astra/media/@@ASTRA_INSTALLER@@.provenance.json"
    destination = "output/installer-media/@@ASTRA_INSTALLER@@.provenance.json"
  }
  provisioner "file" {
    direction = "download"
    source = "/usr/share/nico-astra/media.json"
    destination = "output/installer-media.json"
  }
}
locals {
  vm_format = "qcow2"
  vm_arch = "aarch64"
  vm_cpus = "16"
  vm_memory_mib = "32768"
  vm_ssh_user = "vm"
  vm_probes = jsonencode({version = 1, readiness = {provider = "ssh", user = "vm", timeout = "30s", attempts = 100, interval = "20s", command = ["sh", "-ceu", "test -f /run/vm-nico-control-plane-ready; systemctl is-active --quiet nico-astra-media.service; /snap/bin/microk8s kubectl rollout status deployment/nico-api -n nico-system --timeout=10s >/dev/null"]}})
}
