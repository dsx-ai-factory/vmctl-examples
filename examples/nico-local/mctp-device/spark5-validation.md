<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. -->
<!-- SPDX-License-Identifier: MIT -->

# Spark5 MCTP prototype observations

The BF-26.04-8 BMC on slot 3 uses MCTP over SMBus/I²C bus 5 at address
`0x32`. Its NIC control daemon started with the responder attached. Captures
showed Set Endpoint ID and NC-SI traffic, including the vendor OS-state query.

The BMC-side responder and the DPU-side PCI boot port were attached to the same
logical device. The guest's existing `bfup` service emitted `DPU is ready`;
the opt-in guest hook wrote an aligned 32-bit value to the PCI port. The BMC
responder observed state 0 during guest boot and state 5 after that event. It
answered an OS-state query with 5 after a BMC-only restart while the guest
remained up. This verifies the protocol-side transition; it does not by itself
verify the BMC's Redfish interpretation or tenant enrollment.

The first hook used Python mmap slice assignment and failed with `SIGBUS` on
the guest's Arm platform. A single aligned `ctypes.c_uint32` store worked.
The DPU 3 disk was backed up before installing the hook for this experiment.

Older responders returned unsupported OEM responses without an IANA ID. The
BMC repeatedly killed `ncsi-mctp` for out-of-memory conditions. After the
response included the manufacturer ID and available OEM header, no such kill
was observed during the next several minutes. This is an observed correlation,
not yet proof of the underlying cause.

An isolated run of the firmware's `ncsi-mctp` client under `qemu-arm` also
reproduced a repeated `SO_PEERGROUPS`/`ERANGE` loop before any NC-SI request,
when its private test bus had multiple supplementary groups. With the test
bus groups cleared, the client reached the object mapper normally. This is a
separate userspace-emulation observation; it does not establish why the live
system-emulated BMC previously ran out of memory.

All original DPU resources timed out during OS installation. A targeted retry
of DPU 3 used a new immutable flavor preserving the original flavor's settings
and public-key hook while replacing the compact platform hook. The shared
DPU set uses `OnDelete`; DPU 1 and DPU 2 were not retried. The retry reached
OS Installing and BFB transfer. DPF also reported HTTP 500 for the BMC's
`GetProductDescription`; end-to-end recovery remains unresolved.

On the first targeted retry, DPF reported that the BFB transfer completed, but
the RShim boot request was rejected because the DPU was powered on. Its console
still showed the previous OS, whose ready signal also started DPF's 20-minute
agent wait. The DPU agent did not start and the resource entered Error. A
second retry keeps the DPU powered off: the actual RShim boot-stream staging
file grows while the BMC transfers the BFB. That retry was interrupted during
a provisioning-controller rollout and rejected as a truncated stream. The
controller timeout was set to three hours before the next retry.

The next retry transferred the complete stock BFB, booted the installer and
installed the OS. The BMC reported boot state 0 during installation and state 5
after the new guest emitted its real ready event. DPF accepted OS installation,
and its external reboot request was acknowledged after host 3 restarted into
UEFI and the DPU agent reported a later startup time. DPU 3 reached Ready with
healthy operational conditions. Slots 1 and 2 still require the same retry and
tenant allocation remains to be validated.
