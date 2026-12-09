// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/binary"
)

// Inventory-only value, not a measurement of executed firmware.
const modeledFirmwareVersion = "0.0.0"

// Pinned stock BFB metadata; this is inventory, not the QEMU firmware in use.
const modeledUEFIVersion = "4.15.0-19-g37c6f5adb2"

// handleNCSI supports a small set of observed initialization and query
// commands. Other commands return an explicit unsupported response.
// The input excludes the MCTP message-type byte and Ethernet encapsulation.
func handleNCSI(request []byte, osState byte, uefiVersion string) []byte {
	if len(request) < 20 || request[1] != 1 || request[4]&0x80 != 0 {
		return nil
	}
	payloadLen := int(request[6]&0x0f)<<8 | int(request[7])
	padded := (payloadLen + 3) &^ 3
	if len(request) != 16+padded+4 {
		return nil
	}
	for _, b := range request[16+payloadLen : 16+padded] {
		if b != 0 {
			return nil
		}
	}
	checksum := binary.BigEndian.Uint32(request[16+padded:])
	if checksum != 0 {
		var sum uint32
		for i := 0; i < 16+padded; i += 2 {
			sum += uint32(binary.BigEndian.Uint16(request[i : i+2]))
		}
		if sum+checksum != 0 {
			return nil
		}
	}
	// This is a modeled default, not a measurement or enforcement of real
	// hardware privileges. The corresponding write command is unsupported.
	privileges := request[4] == 0x50 && request[5] == 0x7f && payloadLen == 8 &&
		bytes.Equal(request[16:24], []byte{0, 0, 0x81, 0x19, 0, 0x13, 0x32, 0})
	// Model host RShim access as disabled, as in the spark3 prototype. This
	// does not control or measure the separate BMC-side RShim device.
	hostAccess := request[4] == 0x50 && request[5] == 0x7f && payloadLen == 8 &&
		bytes.Equal(request[16:24], []byte{0, 0, 0x81, 0x19, 0, 0x13, 0x19, 0})
	// Interpreting the firmware's listed fields most-significant first puts
	// host-RShim-disable at bit 19; the BMC's decoding remains unverified.
	hostConfig := request[4] == 0x50 && request[5] == 0x7f && payloadLen == 8 &&
		bytes.Equal(request[16:24], []byte{0, 0, 0x81, 0x19, 0, 0x13, 0x32, 1})
	// spark3 validated zero as DPU mode and an idempotent host-RShim disable.
	dpuMode := request[4] == 0x50 && request[5] == 0x7f && payloadLen == 8 &&
		bytes.Equal(request[16:24], []byte{0, 0, 0x81, 0x19, 0, 0x13, 0x33, 0})
	strapQuery := request[4] == 0x50 && request[5] == 0x7f && payloadLen == 8 &&
		bytes.Equal(request[16:24], []byte{0, 0, 0x81, 0x19, 0, 0, 0x34, 0})
	capabilities := request[4] == 0x16 && request[5] == 0x60 && payloadLen == 0
	osQuery := request[4] == 0x50 && request[5] == 0x7f && payloadLen == 8 &&
		bytes.Equal(request[16:24], []byte{0, 0, 0x81, 0x19, 0, 0x13, 0x17, 0})
	disableHostRshim := request[4] == 0x50 && request[5] == 0x7f && payloadLen == 12 &&
		bytes.Equal(request[16:28], []byte{0, 0, 0x81, 0x19, 0, 0x12, 0x19, 0, 0, 0, 0, 0})
	firmwareVersion := request[4] == 0x50 && request[5] == 0x7f && payloadLen == 12 &&
		bytes.Equal(request[16:23], []byte{0, 0, 0x81, 0x19, 0, 0x13, 0x35}) &&
		request[23] <= 4 &&
		(request[24] == 0 || request[24] == 0x80) &&
		bytes.Equal(request[25:28], []byte{0, 0, 0})
	unsupportedOEM := request[4] == 0x50 && payloadLen >= 4 &&
		!privileges && !hostAccess && !hostConfig && !dpuMode && !osQuery && !strapQuery && !disableHostRshim && !firmwareVersion
	responseLen := 4
	version := modeledFirmwareVersion
	if firmwareVersion && request[23] == 1 {
		version = uefiVersion
		if version == "" {
			version = modeledUEFIVersion
		}
	}
	if privileges || hostAccess || hostConfig || dpuMode || osQuery {
		responseLen += 12 // manufacturer, OEM query header, and default value
	}
	if disableHostRshim {
		responseLen += 8
	}
	if strapQuery {
		responseLen += 16
	}
	if capabilities {
		responseLen = 32
	}
	if unsupportedOEM {
		responseLen += min(payloadLen, 8)
	}
	if firmwareVersion {
		responseLen += 12 + len(version)
	}
	response := make([]byte, 16+((responseLen+3)&^3)+4)
	response[0], response[1], response[3] = request[0], 1, request[3]
	response[4], response[5], response[7] = request[4]|0x80, request[5], byte(responseLen)
	if privileges || hostAccess || hostConfig || dpuMode || osQuery || strapQuery || disableHostRshim {
		copy(response[20:28], request[16:24])
	}
	if unsupportedOEM {
		copy(response[20:20+min(payloadLen, 8)], request[16:16+min(payloadLen, 8)])
	}
	if hostConfig {
		binary.BigEndian.PutUint32(response[28:32], 1<<19)
	}
	if osQuery {
		response[31] = osState
	}
	if capabilities {
		response[47] = 1 // One management channel; no optional features.
	}
	if firmwareVersion {
		copy(response[20:28], request[16:24])
		response[28] = request[24]
		response[31] = byte(len(version))
		copy(response[32:], version)
	}
	clear := request[4] == 0 && payloadLen == 0
	// The observed BMC targets package 3 (channel ID 0x7f). This single
	// endpoint has no shared physical bus or hardware arbitration to configure.
	selectPackage := request[4] == 1 && request[5] == 0x7f && payloadLen == 4 &&
		request[16] == 0 && request[17] == 0 && request[18] == 0 && request[19]&^byte(1) == 0
	if !clear && !selectPackage && !privileges && !hostAccess && !hostConfig && !firmwareVersion && !dpuMode && !disableHostRshim && !osQuery && !strapQuery && !capabilities {
		// Unknown/unsupported command type. Never pretend the DPU is running.
		binary.BigEndian.PutUint16(response[16:18], 3)
		binary.BigEndian.PutUint16(response[18:20], 0x7fff)
	}
	// A zero checksum explicitly means no NC-SI checksum; SMBus PEC protects
	// the entire MCTP packet. The zeroed final four bytes are intentional.
	return response
}
