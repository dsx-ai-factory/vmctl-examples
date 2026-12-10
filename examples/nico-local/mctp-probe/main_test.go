// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT
package main

import (
	"strings"
	"testing"
)

func TestCaptureIsBoundedAndNeverResponds(t *testing.T) {
	p := &probe{address: 0x32, events: make(chan observation, 1)}
	if p.Start(true) {
		t.Fatal("read unexpectedly acknowledged")
	}
	if !p.Start(false) {
		t.Fatal("write not acknowledged")
	}
	for _, b := range []byte{0x0f, 0x07, 0x31} {
		if !p.Write(b) {
			t.Fatal("write rejected")
		}
	}
	p.Stop()
	got := <-p.events
	if got.Address != 0x32 || got.Data != "0f0731" {
		t.Fatalf("unexpected observation: %+v", got)
	}
	if _, response := p.I2CReply(); len(response) != 0 {
		t.Fatal("probe must never reply")
	}
	p.Start(false)
	for i := 0; i < maxFrame; i++ {
		if !p.Write(0xaa) {
			t.Fatal("premature limit")
		}
	}
	if p.Write(0xbb) {
		t.Fatal("oversized write accepted")
	}
	p.Stop()
	select {
	case record := <-p.events:
		t.Fatalf("captured truncated write %v", record)
	default:
	}
}

func TestQueueOverflowAndReset(t *testing.T) {
	p := &probe{address: 0x19, events: make(chan observation, 1)}
	for _, value := range []byte{0x01, 0x02} {
		p.Start(false)
		p.Write(value)
		p.Stop()
	}
	if p.dropped.Load() != 1 {
		t.Fatalf("dropped: %d", p.dropped.Load())
	}
	if got := (<-p.events).Data; !strings.EqualFold(got, "01") {
		t.Fatalf("got %q", got)
	}
	p.Start(false)
	p.Write(3)
	p.Reset()
	p.Stop()
	select {
	case <-p.events:
		t.Fatal("reset leaked a partial transaction")
	default:
	}
}
