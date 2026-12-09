// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT
package main

import (
	"github.com/NVIDIA/vmctl/pkg/device"
	"github.com/NVIDIA/vmctl/pkg/device/native"
	"log"
)

// bootPort is an experimental guest-to-BMC state signal. Only the DPU guest
// can write its BAR; no host-side inventory value can set the running state.
type bootPort struct {
	peers device.Peers
	state byte
}

func (b *bootPort) publish() {
	for _, peer := range b.peers.List() {
		if peer.Port == "ncsi" && peer.Connected {
			b.peers.TrySend(peer.ID, []byte{b.state})
		}
	}
}

func setupBoot(s *native.Setup) error {
	b := &bootPort{peers: s.Peers()}
	if err := s.PCI(device.PCIIdentity{VendorID: 0x1af4, DeviceID: 0x10f5, ClassID: 0x0880, Revision: 1}); err != nil {
		return err
	}
	if err := s.BAR(4096, func(offset uint64, size uint32) uint64 {
		if offset == 0 && size == 4 {
			return uint64(b.state)
		}
		return 0
	}, func(offset, value uint64, size uint32) {
		if offset == 0 && size == 4 && (value == 0 || value == 5) {
			b.state = byte(value)
			b.publish()
		}
	}); err != nil {
		return err
	}
	if err := s.NoInterrupts(); err != nil {
		return err
	}
	if _, err := s.OnEvent(func() error {
		// A BMC reset requests a fresh snapshot. Drain requests so the peer
		// notification queue does not retain stale work.
		for range 64 {
			if _, ok := b.peers.TryReceive(); !ok {
				break
			}
		}
		b.publish()
		return nil
	}); err != nil {
		return err
	}
	if err := s.OnReset(func() { b.state = 0; b.publish() }); err != nil {
		return err
	}
	return s.Attach()
}

func (e *endpoint) bootState() byte { return byte(e.osState.Load()) }

// The subscription worker exclusively consumes peer messages; I2C callbacks
// read only the atomic state and never wait on the peer transport.
func (e *endpoint) refreshBootState() {
	if e.peers == nil {
		return
	}
	connected := make(map[device.PeerID]bool)
	for _, peer := range e.peers.List() {
		if peer.Port == "boot" && peer.Connected {
			connected[peer.ID] = true
		}
	}
	if len(connected) != 1 {
		e.setBootState(0xff)
		return
	}
	for range 64 {
		message, ok := e.peers.TryReceive()
		if !ok {
			break
		}
		if connected[message.From] && len(message.Data) == 1 && (message.Data[0] == 0 || message.Data[0] == 5) {
			e.setBootState(message.Data[0])
		}
	}
}

func (e *endpoint) setBootState(state byte) {
	previous := e.osState.Swap(uint32(state))
	if previous != uint32(state) {
		log.Printf("nico-mctp: observed DPU boot state %d", state)
	}
}
