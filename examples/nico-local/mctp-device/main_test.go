// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/hex"
	"testing"
)

func packet(payload ...byte) []byte {
	body := []byte{0x0f, byte(1 + 4 + len(payload)), 0x31, 1, 100, 11, 0xca}
	body = append(body, payload...)
	return append(body, smbusPEC(append([]byte{0x64}, body...)))
}
func transact(t *testing.T, e *endpoint, request []byte) (byte, []byte) {
	t.Helper()
	if !e.Start(false) {
		t.Fatal("START rejected")
	}
	for _, b := range request {
		if !e.Write(b) {
			t.Fatal("write rejected")
		}
	}
	e.Stop()
	return e.I2CReply()
}
func TestRecordedSetEndpointRequest(t *testing.T) {
	e := &endpoint{}
	request, _ := hex.DecodeString("0f0a3101000bc8008001006477")
	dest, response := transact(t, e, request)
	if dest != 0x18 || e.eid != 100 {
		t.Fatalf("dest=%x eid=%d", dest, e.eid)
	}
	want := []byte{0x0f, 0x0c, 0x65, 1, 11, 100, 0xc0, 0, 0, 1, 0, 0, 100, 0}
	if len(response) != len(want)+1 || !bytes.Equal(response[:len(want)], want) {
		t.Fatalf("unexpected block %x", response)
	}
	if got := smbusPEC(append([]byte{0x30}, response...)); got != 0 {
		t.Fatalf("bad response PEC: %x", got)
	}
	if _, again := e.I2CReply(); len(again) != 0 {
		t.Fatal("reply delivered twice")
	}
}
func TestControlDiscoveryAndReset(t *testing.T) {
	e := &endpoint{eid: 100, uuid: [16]byte{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}}
	for _, tc := range []struct{ request, body []byte }{
		{[]byte{0, 0x85, 2}, []byte{0, 100, 0, 0}},
		{[]byte{0, 0x85, 3}, append([]byte{0}, e.uuid[:]...)},
		{[]byte{0, 0x85, 5}, []byte{0, 2, 0, 2}},
	} {
		dst, out := transact(t, e, packet(tc.request...))
		if dst != 0x18 || len(out) < 11 || !bytes.Equal(out[10:len(out)-1], tc.body) {
			t.Fatalf("request %x: %x", tc.request, out)
		}
		if out[9] != tc.request[2] || out[8] != 5 || out[6]&7 != 2 {
			t.Fatalf("response tags/instance mismatch: %x", out)
		}
	}
	e.Reset()
	if e.eid != 0 {
		t.Fatal("reset retained assigned EID")
	}
}
func TestMalformedAndUnsupportedPackets(t *testing.T) {
	bad := []byte{0x0f, 0x0a, 0x31, 1, 0, 11, 0xc8, 0, 0x80, 1, 0, 100, 0}
	e := &endpoint{}
	if d, r := transact(t, e, bad); d != 0 || r != nil || e.eid != 0 {
		t.Fatalf("invalid PEC accepted %d %x", d, r)
	}
	request := packet(0, 0x80, 0x77)
	e.eid = 100
	d, r := transact(t, e, request)
	if d != 0x18 || len(r) < 11 || r[10] != 5 {
		t.Fatalf("unexpected unsupported response %d %x", d, r)
	}
	request = packet(2, 0, 0)
	if d, r = transact(t, e, request); d != 0 || r != nil {
		t.Fatal("truncated NC-SI accepted")
	}
}
func TestUUIDValidation(t *testing.T) {
	for _, bad := range []string{"", "00000000-0000-0000-0000-000000000000", "not-a-uuid"} {
		if _, err := parseUUID(bad); err == nil {
			t.Fatalf("accepted %q", bad)
		}
	}
	if _, err := parseUUID("af03ea16-877c-40c0-aee9-cc5c50b38508"); err != nil {
		t.Fatal(err)
	}
}

func TestNCSIInitializationAndUnsupportedState(t *testing.T) {
	e := &endpoint{eid: 100}
	header := make([]byte, 20)
	header[1] = 1
	header[3] = 42
	header[5] = 0
	d, out := transact(t, e, packet(append([]byte{2}, header...)...))
	if d != 0x18 || len(out) != 33 || out[7] != 2 || out[9] != 1 || out[11] != 42 || out[12] != 0x80 || out[15] != 4 || !bytes.Equal(out[24:28], []byte{0, 0, 0, 0}) {
		t.Fatalf("bad clear response: %x", out)
	}
	header[4] = 0x50
	_, out = transact(t, e, packet(append([]byte{2}, header...)...))
	if len(out) != 33 || !bytes.Equal(out[24:28], []byte{0, 3, 0x7f, 0xff}) {
		t.Fatalf("unsupported query: %x", out)
	}
	header[19] = 1
	if d, out = transact(t, e, packet(append([]byte{2}, header...)...)); d != 0 || out != nil {
		t.Fatalf("bad checksum accepted: %x", out)
	}
}

func TestRecordedSelectPackage(t *testing.T) {
	e := &endpoint{eid: 100}
	request, err := hex.DecodeString("0f1e3101640bce0200010001017f0004000000000000000000000000fffffe7ba4")
	if err != nil {
		t.Fatal(err)
	}
	dest, response := transact(t, e, request)
	if dest != 0x18 || len(response) != 33 || response[6] != 0xc6 ||
		response[11] != 1 || response[12] != 0x81 || response[13] != 0x7f ||
		!bytes.Equal(response[24:28], []byte{0, 0, 0, 0}) ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad Select Package response: dest=%x response=%x", dest, response)
	}
}

func TestRecordedHostPrivilegeQuery(t *testing.T) {
	e := &endpoint{eid: 100}
	request, err := hex.DecodeString("0f223101640bce0200010001507f000800000000000000000000811900133200fffefc4b3b")
	if err != nil {
		t.Fatal(err)
	}
	dest, response := transact(t, e, request)
	want := []byte{0, 0, 0, 0, 0, 0, 0x81, 0x19, 0, 0x13, 0x32, 0, 0, 0, 0, 0}
	if dest != 0x18 || len(response) != 45 || response[6] != 0xc6 ||
		response[12] != 0xd0 || response[13] != 0x7f || response[15] != 16 ||
		!bytes.Equal(response[24:40], want) ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad privilege query response: dest=%x response=%x", dest, response)
	}
}

func TestRecordedHostAccessQuery(t *testing.T) {
	e := &endpoint{eid: 100}
	request, err := hex.DecodeString("0f223101640bce0200010001507f000800000000000000000000811900131900ffff154ba1")
	if err != nil {
		t.Fatal(err)
	}
	dest, response := transact(t, e, request)
	want := []byte{0, 0, 0, 0, 0, 0, 0x81, 0x19, 0, 0x13, 0x19, 0, 0, 0, 0, 0}
	if dest != 0x18 || len(response) != 45 || response[6] != 0xc6 ||
		response[12] != 0xd0 || response[13] != 0x7f || response[15] != 16 ||
		!bytes.Equal(response[24:40], want) ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad host access response: dest=%x response=%x", dest, response)
	}
}

func TestRecordedHostPrivilegeConfigurationQuery(t *testing.T) {
	e := &endpoint{eid: 100}
	request, err := hex.DecodeString("0f223101640bce0200010001507f000800000000000000000000811900133201fffefc4a5e")
	if err != nil {
		t.Fatal(err)
	}
	dest, response := transact(t, e, request)
	want := []byte{0, 0, 0, 0, 0, 0, 0x81, 0x19, 0, 0x13, 0x32, 1, 0, 8, 0, 0}
	if dest != 0x18 || len(response) != 45 || response[6] != 0xc6 ||
		response[12] != 0xd0 || response[13] != 0x7f || response[15] != 16 ||
		!bytes.Equal(response[24:40], want) ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad host privilege configuration response: dest=%x response=%x", dest, response)
	}
}

func TestRecordedATFVersionQuery(t *testing.T) {
	e := &endpoint{eid: 100}
	request, err := hex.DecodeString("0f263101640bce0200010001507f000c0000000000000000000081190013350000000000fffef94727")
	if err != nil {
		t.Fatal(err)
	}
	dest, response := transact(t, e, request)
	if dest != 0x18 || len(response) != 53 || response[12] != 0xd0 || response[15] != 21 ||
		!bytes.Equal(response[24:40], []byte{0, 0, 0, 0, 0, 0, 0x81, 0x19, 0, 0x13, 0x35, 0, 0, 0, 0, 5}) ||
		string(response[40:45]) != modeledFirmwareVersion ||
		!bytes.Equal(response[45:52], make([]byte, 7)) ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad modeled ATF version response: dest=%x response=%x", dest, response)
	}
}

func TestRecordedPendingATFVersionQuery(t *testing.T) {
	e := &endpoint{eid: 100}
	request, err := hex.DecodeString("0f263101640bce0200010001507f000c0000000000000000000081190013350080000000fffe79472e")
	if err != nil {
		t.Fatal(err)
	}
	dest, response := transact(t, e, request)
	if dest != 0x18 || len(response) != 53 || response[12] != 0xd0 || response[15] != 21 ||
		!bytes.Equal(response[24:40], []byte{0, 0, 0, 0, 0, 0, 0x81, 0x19, 0, 0x13, 0x35, 0, 0x80, 0, 0, 5}) ||
		string(response[40:45]) != modeledFirmwareVersion ||
		!bytes.Equal(response[45:52], make([]byte, 7)) ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad modeled pending ATF version response: dest=%x response=%x", dest, response)
	}
}

func TestRecordedBMCVersionQuery(t *testing.T) {
	e := &endpoint{eid: 100}
	request, err := hex.DecodeString("0f263101640bce0200010001507f000c0000000000000000000081190013350200000000fffef945db")
	if err != nil {
		t.Fatal(err)
	}
	dest, response := transact(t, e, request)
	if dest != 0x18 || len(response) != 53 || response[12] != 0xd0 || response[15] != 21 ||
		!bytes.Equal(response[24:40], []byte{0, 0, 0, 0, 0, 0, 0x81, 0x19, 0, 0x13, 0x35, 2, 0, 0, 0, 5}) ||
		string(response[40:45]) != modeledFirmwareVersion ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad modeled BMC version response: dest=%x response=%x", dest, response)
	}
	// Pending uses the same command with the pending selector set.
	request[32] = 0x80
	clear(request[36:40]) // NC-SI checksum omitted
	request[40] = smbusPEC(append([]byte{0x64}, request[:40]...))
	dest, response = transact(t, e, request)
	if dest != 0x18 || len(response) != 53 || response[36] != 0x80 ||
		string(response[40:45]) != modeledFirmwareVersion ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad modeled pending BMC version response: dest=%x response=%x", dest, response)
	}
}

func TestOtherFirmwareInventoryQueries(t *testing.T) {
	for _, tc := range []struct {
		component byte
		version   string
	}{{1, modeledUEFIVersion}, {3, modeledFirmwareVersion}, {4, modeledFirmwareVersion}} {
		for _, pending := range []byte{0, 0x80} {
			e := &endpoint{eid: 100}
			ncsi := make([]byte, 32)
			ncsi[1], ncsi[4], ncsi[5], ncsi[7] = 1, 0x50, 0x7f, 12
			copy(ncsi[16:28], []byte{0, 0, 0x81, 0x19, 0, 0x13, 0x35, tc.component, pending, 0, 0, 0})
			dest, response := transact(t, e, packet(append([]byte{2}, ncsi...)...))
			if dest != 0x18 || len(response) < 45 || response[35] != tc.component ||
				response[36] != pending || int(response[39]) != len(tc.version) ||
				string(response[40:40+len(tc.version)]) != tc.version ||
				smbusPEC(append([]byte{0x30}, response...)) != 0 {
				t.Fatalf("component=%d pending=%x: %x", tc.component, pending, response)
			}
		}
	}
}

func TestUnsupportedOEMRetainsManufacturerAndHeader(t *testing.T) {
	e := &endpoint{eid: 100}
	request, err := hex.DecodeString("0f223101640bce0200010001507f000800000000000000000000811900003400fffefa5e6d")
	if err != nil {
		t.Fatal(err)
	}
	// Use an unknown OEM selector while retaining the captured packet shape.
	request[30] = 0x7e
	clear(request[32:36])
	request[36] = smbusPEC(append([]byte{0x64}, request[:36]...))
	dest, response := transact(t, e, request)
	if dest != 0x18 || len(response) != 41 || response[15] != 12 ||
		!bytes.Equal(response[24:36], []byte{0, 3, 0x7f, 0xff, 0, 0, 0x81, 0x19, 0, 0, 0x7e, 0}) ||
		smbusPEC(append([]byte{0x30}, response...)) != 0 {
		t.Fatalf("bad unsupported OEM response: dest=%x response=%x", dest, response)
	}
}

func TestCapturedStrapAndCapabilitiesQueries(t *testing.T) {
	for _, tc := range []struct {
		wire             string
		length, replyLen int
	}{
		{"0f223101640bce0200010001507f000800000000000000000000811900003400fffefa5e6d", 20, 49},
		{"0f1a3101640bce0200010001166000000000000000000000ffffe99e38", 32, 61},
	} {
		e := &endpoint{eid: 100}
		request, err := hex.DecodeString(tc.wire)
		if err != nil {
			t.Fatal(err)
		}
		dest, response := transact(t, e, request)
		if dest != 0x18 || len(response) != tc.replyLen || int(response[15]) != tc.length ||
			!bytes.Equal(response[24:28], []byte{0, 0, 0, 0}) ||
			smbusPEC(append([]byte{0x30}, response...)) != 0 {
			t.Fatalf("bad query response: dest=%x response=%x", dest, response)
		}
		if tc.length == 32 && response[55] != 1 {
			t.Fatalf("bad channel count: %x", response)
		}
	}
}

func TestModeAndIdempotentHostRshimDisable(t *testing.T) {
	for _, tc := range []struct {
		payload []byte
		length  byte
	}{
		{[]byte{0, 0, 0x81, 0x19, 0, 0x13, 0x33, 0}, 16},
		{[]byte{0, 0, 0x81, 0x19, 0, 0x12, 0x19, 0, 0, 0, 0, 0}, 12},
	} {
		e := &endpoint{eid: 100}
		ncsi := make([]byte, 16+len(tc.payload)+4)
		ncsi[1], ncsi[4], ncsi[5], ncsi[7] = 1, 0x50, 0x7f, byte(len(tc.payload))
		copy(ncsi[16:], tc.payload)
		dest, response := transact(t, e, packet(append([]byte{2}, ncsi...)...))
		if dest != 0x18 || len(response) < 36 || response[15] != tc.length ||
			!bytes.Equal(response[24:28], []byte{0, 0, 0, 0}) ||
			!bytes.Equal(response[28:36], tc.payload[:8]) ||
			smbusPEC(append([]byte{0x30}, response...)) != 0 {
			t.Fatalf("request %x: %x", tc.payload, response)
		}
	}
	// The model does not claim to enable host RShim.
	request := make([]byte, 32)
	request[1], request[4], request[5], request[7] = 1, 0x50, 0x7f, 12
	copy(request[16:28], []byte{0, 0, 0x81, 0x19, 0, 0x12, 0x19, 0, 0, 0, 0, 1})
	response := handleNCSI(request, 0xff, "")
	if !bytes.Equal(response[16:20], []byte{0, 3, 0x7f, 0xff}) {
		t.Fatalf("host RShim enable was not rejected: %x", response)
	}
}
