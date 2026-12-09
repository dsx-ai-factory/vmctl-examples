// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT

// nico-mctp is an experimental single-packet MCTP discovery endpoint.
package main

import (
	"encoding/hex"
	"fmt"
	"log"
	"os"
	"strings"
	"sync/atomic"

	"github.com/NVIDIA/vmctl/pkg/device"
	"github.com/NVIDIA/vmctl/pkg/device/native"
)

const targetAddress = 0x32
const maxTransaction = 255

type endpoint struct {
	eid         byte
	uuid        [16]byte
	uefiVersion string
	request     []byte
	reply       []byte
	destination byte
	receiving   bool
	peers       device.Peers
	osState     atomic.Uint32
}

var _ device.I2CResponder = (*endpoint)(nil)

func (e *endpoint) Start(read bool) bool {
	e.request = e.request[:0]
	e.destination, e.reply = 0, nil
	e.receiving = !read
	return e.receiving
}
func (e *endpoint) Write(b byte) bool {
	if !e.receiving || len(e.request) >= maxTransaction {
		e.receiving = false
		return false
	}
	e.request = append(e.request, b)
	return true
}
func (*endpoint) Read() byte { return 0xff }
func (*endpoint) NACK()      {}
func (e *endpoint) Stop() {
	if !e.receiving {
		return
	}
	e.receiving = false
	e.destination, e.reply = e.handle(e.request)
}
func (e *endpoint) I2CReply() (byte, []byte) {
	dest, data := e.destination, e.reply
	e.destination, e.reply = 0, nil
	return dest, data
}
func (e *endpoint) Reset() {
	e.eid, e.destination, e.request, e.reply, e.receiving = 0, 0, nil, nil, false
	e.osState.Store(0xff)
	if e.peers != nil {
		for _, peer := range e.peers.List() {
			if peer.Port == "boot" && peer.Connected {
				e.peers.TrySend(peer.ID, []byte{0x42})
			}
		}
	}
}

// smbusPEC implements CRC-8 over the destination write address and block.
func smbusPEC(data []byte) byte {
	var crc byte
	for _, b := range data {
		crc ^= b
		for i := 0; i < 8; i++ {
			if crc&0x80 != 0 {
				crc = crc<<1 ^ 0x07
			} else {
				crc <<= 1
			}
		}
	}
	return crc
}

func (e *endpoint) handle(block []byte) (byte, []byte) {
	// Block: command, count, source address, MCTP header, message, PEC.
	if len(block) < 11 || block[0] != 0x0f || int(block[1])+3 != len(block) || block[2]&1 != 1 {
		return 0, nil
	}
	physical := block[2] >> 1
	if physical < 8 || physical > 0x77 || physical == targetAddress {
		return 0, nil
	}
	if smbusPEC(append([]byte{targetAddress << 1}, block[:len(block)-1]...)) != block[len(block)-1] {
		return 0, nil
	}
	packet := block[3 : len(block)-1]
	if len(packet) < 7 || packet[0] != 1 || packet[3]&0xf8 != 0xc8 {
		return 0, nil
	}
	if packet[1] != 0 && packet[1] != e.eid {
		return 0, nil
	}
	message := packet[4:]
	if message[0] == 2 {
		ncsi := handleNCSI(message[1:], e.bootState(), e.uefiVersion)
		if ncsi == nil {
			return 0, nil
		}
		if len(message) == 29 && message[5] == 0x50 && message[6] == 0x7f &&
			message[17] == 0 && message[18] == 0 && message[19] == 0x81 && message[20] == 0x19 &&
			message[21] == 0 && message[22] == 0x13 && message[23] == 0x17 && message[24] == 0 {
			log.Printf("nico-mctp: OS state query response %d", ncsi[31])
		}
		response := []byte{1, packet[2], e.eid, 0xc0 | (packet[3] & 7), 2}
		return makeReply(physical, append(response, ncsi...))
	}
	if message[0] != 0 || message[1]&0xc0 != 0x80 {
		return 0, nil
	}
	op, data := message[2], message[3:]
	completion := byte(0)
	var body []byte
	switch op {
	case 1: // Set Endpoint ID
		if len(data) != 2 {
			completion = 3
		} else if data[0] > 1 || data[1] == 0 || data[1] == 0xff {
			completion = 2
		} else {
			e.eid = data[1]
			body = []byte{0, e.eid, 0}
		}
	case 2: // Get Endpoint ID
		if len(data) != 0 {
			completion = 3
		} else {
			body = []byte{e.eid, 0, 0}
		}
	case 3: // Get Endpoint UUID
		if len(data) != 0 {
			completion = 3
		} else {
			body = append(body, e.uuid[:]...)
		}
	case 5: // Get Message Type Support.
		if len(data) != 0 {
			completion = 3
		} else {
			body = []byte{2, 0, 2}
		}
	default:
		completion = 5 // unsupported command
	}
	response := []byte{1, packet[2], e.eid, 0xc0 | (packet[3] & 7), 0, message[1] & 0x1f, op, completion}
	response = append(response, body...)
	return makeReply(physical, response)
}

func makeReply(physical byte, response []byte) (byte, []byte) {
	out := []byte{0x0f, byte(1 + len(response)), targetAddress<<1 | 1}
	out = append(out, response...)
	out = append(out, smbusPEC(append([]byte{physical << 1}, out...)))
	return physical, out
}

func parseUUID(text string) ([16]byte, error) {
	var uuid [16]byte
	if len(text) != 36 || text[8] != '-' || text[13] != '-' || text[18] != '-' || text[23] != '-' {
		return uuid, fmt.Errorf("uuid must be a canonical UUID")
	}
	decoded, err := hex.DecodeString(strings.ReplaceAll(text, "-", ""))
	if err != nil || len(decoded) != len(uuid) {
		return uuid, fmt.Errorf("uuid must be a canonical UUID")
	}
	copy(uuid[:], decoded)
	if uuid == [16]byte{} {
		return uuid, fmt.Errorf("uuid must not be nil")
	}
	return uuid, nil
}

func setup(s *native.Setup) error {
	if s.Port() == "boot" {
		return setupBoot(s)
	}
	e := &endpoint{peers: s.Peers()}
	e.osState.Store(0xff)
	var subscription device.PeerSubscription
	var stopped chan struct{}
	if err := s.I2CTarget(5, targetAddress, e); err != nil {
		return err
	}
	if err := s.OnReset(e.Reset); err != nil {
		return err
	}
	if err := s.OnClose(func() error {
		if subscription != nil {
			subscription.Close()
			<-stopped
		}
		return nil
	}); err != nil {
		return err
	}
	if err := s.OnAttach(func() error {
		value, ok := s.Parameter("uuid")
		if !ok {
			return fmt.Errorf("MCTP endpoint requires a stable uuid parameter")
		}
		var err error
		e.uuid, err = parseUUID(value)
		if err != nil {
			return err
		}
		e.uefiVersion = modeledUEFIVersion
		if configured, ok := s.Parameter("uefi_version"); ok {
			if len(configured) == 0 || len(configured) > 24 {
				return fmt.Errorf("uefi_version must contain 1 to 24 printable ASCII bytes")
			}
			for _, c := range []byte(configured) {
				if c < 0x20 || c > 0x7e {
					return fmt.Errorf("uefi_version must contain printable ASCII bytes")
				}
			}
			e.uefiVersion = configured
		}
		observable, ok := e.peers.(device.ObservablePeers)
		if !ok {
			return fmt.Errorf("MCTP boot-state peer notifications unavailable")
		}
		subscription = observable.Subscribe()
		stopped = make(chan struct{})
		go func() {
			defer close(stopped)
			for range subscription.Changes() {
				e.refreshBootState()
			}
		}()
		return nil
	}); err != nil {
		return err
	}
	return s.Attach()
}
func init() {
	if err := native.RegisterSetup("nico-mctp", []string{"ncsi", "boot"}, setup); err != nil {
		log.Fatal(err)
	}
}
func main() {
	if err := native.WriteDescriptor(os.Stdout); err != nil {
		log.Fatal(err)
	}
}
