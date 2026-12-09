<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. -->
<!-- SPDX-License-Identifier: MIT -->

# Experimental NICo MCTP device

This isolated prototype implements single-packet MCTP discovery over SMBus at
I²C bus 5, seven-bit address `0x32`, for the stock DPU BMC. It handles Set/Get
Endpoint ID, Get Endpoint UUID, and Get Message Type Support. It accepts the
NC-SI Clear Initial State and Select Package for the package observed on spark5
(package 3). It also answers the observed NVIDIA OEM host-privilege query with
an all-default value for this virtual model. It does not enforce DPU host
privileges and does not support changing them. Other NC-SI commands are unsupported.
Unsupported OEM replies retain the manufacturer ID and available OEM header.
The observed strap-options query returns an empty validity mask, and the
single management channel reports no optional NC-SI capabilities.
The observed host RShim access query returns disabled, matching the spark3
prototype; it does not inspect or control the separate BMC-side RShim device.
The model also reports DPU mode and accepts an idempotent host-RShim disable;
it does not enforce access control or support enabling host RShim.
The host privilege configuration query likewise reports host RShim disabled
and other modeled fields at zero; it does not enforce those settings.
Its bit ordering is inferred from the firmware's field list and still needs
validation against the BMC's decoded value.
The current and pending ATF, BMC, CEC, and NIC version queries report the
synthetic inventory value `0.0.0`. UEFI queries return the version recorded in
the pinned stock BFB metadata. These values do not measure running firmware or
imply a real firmware update. The DPU VM
executes QEMU firmware, not BlueField ATF. The response layout and the BMC's
interpretation of this value still need live validation.
The OS-state query uses an experimental paired PCI `boot` port. An opted-in
guest hook signals OS-up only after the guest emits `DPU is ready`; a missing
peer reports unknown, and device reset requests a fresh snapshot. On spark5,
the stock BMC and installed DPU guest exchanged state 0 during boot and state 5
after the guest's ready event, including after a BMC-only restart. Redfish's
decoded state and end-to-end provisioning still require validation. Do not use
the device as a production implementation.

Each logical device requires a stable, non-nil canonical `uuid` parameter;
use distinct UUIDs for distinct DPUs. The `uefi_version` parameter supplies
the pinned BFB inventory value (1–24 printable ASCII bytes). EID assignment is volatile and clears
when the device resets. Invalid lengths, PECs, source addresses, fragmented
messages, and unsupported message types are dropped. The device does not yet
implement multi-packet MCTP, full NC-SI channel setup, or checkpointing.

The successful earlier spark3 firmware test used a 20 ms delayed I²C reply.
The current vmctl I²C ABI delivers replies as soon as the bus becomes available;
that difference is untested with BF-26.04-8 and may require a frontend change.
The spark3 test also used a different firmware and QEMU version.

Run `go test -race ./...` and `go vet ./...` here. The tests include the exact
Set Endpoint ID request captured from spark5, invalid PEC rejection, response
delivery, EID reset, UUID validation, and captured Select Package and host
privilege, host RShim access, host privilege configuration, and modeled ATF
and BMC version query requests.
