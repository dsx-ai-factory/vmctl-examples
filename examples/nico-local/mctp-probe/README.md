<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. -->
<!-- SPDX-License-Identifier: MIT -->

# NICo BMC MCTP probe

This diagnostic device records writes addressed to a candidate NIC MCTP
endpoint on the stock BMC's I²C bus 5. It is not an NC-SI responder and does
not model a DPU's boot state. Do not use it as a production device or attach it
to a BMC whose management traffic must not be disturbed: it ACKs writes and
sends no replies.

The firmware's `nic_cfg.json` specifies `i2c_slave_address: 50`. NVIDIA's
published libmctp passes the configured destination to the Linux I²C message
address field, so the expected seven-bit address is `0x32`. The descriptor
also offers `addr-19` (`0x19`) for comparison if the firmware's bundled version
behaves differently. Select one port for a probe. To observe both
simultaneously use separate logical device instances: each writes its own
capture file.

Transactions are recorded in the logical device filesystem as
`mctp-probe.jsonl`, with a UTC timestamp, selected seven-bit address, and
hex-encoded transaction bytes. Captures may contain management data; handle
and delete them accordingly. The writer truncates the file on attachment,
uses owner-only permissions, records at most 4096 messages, and reports queue
overflow in a later record. Truncated oversized transactions are discarded.
I²C callbacks enqueue to a bounded in-memory queue; filesystem writes run in
a worker. Closing an attachment stops and joins the worker.

Run `go test -race ./...` in this directory. `go run .` emits the device
descriptor. A real capture still needs an explicitly authorized device
attachment and suitable lifecycle handling for the existing BMC. A successful
capture does not establish that the BMC can discover a functioning endpoint:
implementing MCTP responses and an observed boot-state path is separate work.
