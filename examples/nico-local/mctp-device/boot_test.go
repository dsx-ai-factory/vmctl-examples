// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"testing"

	"github.com/NVIDIA/vmctl/pkg/device"
)

type fakeBootPeers struct {
	peers []device.PeerInfo
	queue []device.Message
}

func TestOSStateQueryUsesGuestState(t *testing.T) {
	req := make([]byte, 28)
	req[1], req[4], req[5], req[7] = 1, 0x50, 0x7f, 8
	copy(req[16:24], []byte{0, 0, 0x81, 0x19, 0, 0x13, 0x17, 0})
	for _, state := range []byte{0, 5, 0xff} {
		out := handleNCSI(req, state, "")
		if len(out) != 36 || !bytes.Equal(out[16:20], []byte{0, 0, 0, 0}) || out[31] != state {
			t.Fatalf("state %d: %x", state, out)
		}
	}
}

func (p *fakeBootPeers) List() []device.PeerInfo { return p.peers }
func (p *fakeBootPeers) TrySend(id device.PeerID, data []byte) device.SendResult {
	p.queue = append(p.queue, device.Message{From: id, Data: append([]byte(nil), data...)})
	return device.SendQueued
}
func (p *fakeBootPeers) TryReceive() (device.Message, bool) {
	if len(p.queue) == 0 {
		return device.Message{}, false
	}
	m := p.queue[0]
	p.queue = p.queue[1:]
	return m, true
}

func TestGuestBootStateRequiresConnectedPeer(t *testing.T) {
	p := &fakeBootPeers{peers: []device.PeerInfo{{ID: "dpu", Port: "boot", Connected: true}}}
	e := &endpoint{peers: p}
	e.osState.Store(0xff)
	if got := e.bootState(); got != 0xff {
		t.Fatalf("initial state %d", got)
	}
	p.queue = []device.Message{{From: "other", Data: []byte{5}}, {From: "dpu", Data: []byte{5}}}
	e.refreshBootState()
	if got := e.bootState(); got != 5 {
		t.Fatalf("guest-ready state %d", got)
	}
	p.queue = []device.Message{{From: "dpu", Data: []byte{0}}}
	e.refreshBootState()
	if got := e.bootState(); got != 0 {
		t.Fatalf("reset state %d", got)
	}
	p.peers[0].Connected = false
	e.refreshBootState()
	if got := e.bootState(); got != 0xff {
		t.Fatalf("disconnected state %d", got)
	}
	p.peers[0].Connected = true
	e.refreshBootState()
	if got := e.bootState(); got != 0xff {
		t.Fatalf("reconnected state without signal %d", got)
	}
}

func TestBootPortPublishesOnlyToConnectedBMC(t *testing.T) {
	p := &fakeBootPeers{peers: []device.PeerInfo{
		{ID: "bmc", Port: "ncsi", Connected: true},
		{ID: "other", Port: "boot", Connected: true},
		{ID: "offline", Port: "ncsi", Connected: false},
	}}
	b := &bootPort{peers: p, state: 5}
	b.publish()
	if len(p.queue) != 1 || p.queue[0].From != "bmc" || !bytes.Equal(p.queue[0].Data, []byte{5}) {
		t.Fatalf("unexpected boot-state messages: %+v", p.queue)
	}
}

func TestBMCResetRequestsFreshGuestState(t *testing.T) {
	p := &fakeBootPeers{peers: []device.PeerInfo{{ID: "dpu", Port: "boot", Connected: true}}}
	e := &endpoint{peers: p}
	e.osState.Store(5)
	e.Reset()
	if e.bootState() != 0xff || len(p.queue) != 1 || p.queue[0].From != "dpu" ||
		!bytes.Equal(p.queue[0].Data, []byte{0x42}) {
		t.Fatalf("reset did not request fresh state: state=%d messages=%+v", e.bootState(), p.queue)
	}
}

func TestStockFirmwareControlsBootState(t *testing.T) {
	peers := &fakeBootPeers{peers: []device.PeerInfo{{ID: "bmc", Port: "ncsi", Connected: true}}}
	b := &bootPort{peers: peers}
	if got := b.firmware(bootServiceUID, [7]uint64{}); got != [4]uint64{0x89c036b4, 0x11e6e7d7, 0x1a009787, 0xc4bf00ca} {
		t.Fatalf("service UUID %x", got)
	}
	b.write(0, 5, 4)
	if b.state != 0 || len(peers.queue) != 0 {
		t.Fatal("unexpected early readiness")
	}
	b.write(0x3000, 127, 8)
	b.write(0x3010, 42, 8)
	b.write(0x3000, 127, 8)
	if b.read(0x3010, 8) != 42 || b.index != 0 || b.read(0x2000, 8) != 0 || b.read(0x2000, 8) != 1 {
		t.Fatal("scratchpad or semaphore mismatch")
	}
	if got := b.firmware(bootOSUp, [7]uint64{}); got != [4]uint64{} {
		t.Fatalf("OS-up returned %x", got)
	}
	b.reset()
	if len(peers.queue) != 2 || !bytes.Equal(peers.queue[0].Data, []byte{5}) || !bytes.Equal(peers.queue[1].Data, []byte{0}) || b.locked || b.scratch[127] != 0 {
		t.Fatal("wrong boot lifecycle")
	}
}
