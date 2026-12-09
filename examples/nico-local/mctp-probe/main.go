// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT

// mctp-probe records transactions sent to a candidate NIC MCTP address.
// It deliberately does not respond or claim that a DPU has booted.
package main

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"log"
	"os"
	"sync"
	"sync/atomic"
	"time"

	"github.com/NVIDIA/vmctl/pkg/device"
	"github.com/NVIDIA/vmctl/pkg/device/native"
)

const maxFrame = 255
const maxRecords = 4096

type observation struct {
	Time    time.Time `json:"time"`
	Address byte      `json:"address"`
	Data    string    `json:"data"`
	Dropped uint64    `json:"dropped,omitempty"`
}

type probe struct {
	address   byte
	data      []byte
	accepting bool
	events    chan observation
	dropped   atomic.Uint64
}

var _ device.I2CResponder = (*probe)(nil)

func (p *probe) Start(read bool) bool {
	p.data = p.data[:0]
	p.accepting = !read
	return p.accepting
}
func (p *probe) Write(b byte) bool {
	if !p.accepting || len(p.data) >= maxFrame {
		p.accepting = false
		return false
	}
	p.data = append(p.data, b)
	return true
}
func (*probe) Read() byte { return 0xff }
func (*probe) NACK()      {}
func (p *probe) Stop() {
	if !p.accepting {
		return
	}
	p.accepting = false
	if len(p.data) == 0 {
		return
	}
	record := observation{Time: time.Now().UTC(), Address: p.address, Data: hex.EncodeToString(p.data)}
	select {
	case p.events <- record:
	default:
		p.dropped.Add(1)
	}
}
func (*probe) I2CReply() (uint8, []byte) { return 0, nil }
func (p *probe) Reset()                  { p.data = nil; p.accepting = false }

func setup(s *native.Setup) error {
	var address byte
	switch s.Port() {
	case "addr-19":
		address = 0x19
	case "addr-32":
		address = 0x32
	default:
		return fmt.Errorf("unknown probe port %q", s.Port())
	}
	p := &probe{address: address, events: make(chan observation, 128)}
	var worker sync.WaitGroup
	if err := s.UseFilesystem(); err != nil {
		return err
	}
	if err := s.I2CTarget(5, address, p); err != nil {
		return err
	}
	if err := s.OnReset(p.Reset); err != nil {
		return err
	}
	if err := s.OnAttach(func() error {
		fs, err := s.VMD().FS()
		if err != nil {
			return err
		}
		worker.Add(1)
		go func() {
			defer worker.Done()
			file, err := fs.OpenFile("mctp-probe.jsonl", os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0600)
			if err != nil {
				log.Printf("mctp-probe: cannot open observation file: %v", err)
				return
			}
			defer file.Close()
			encoder := json.NewEncoder(file)
			for i := 0; i < maxRecords; i++ {
				record, ok := <-p.events
				if !ok {
					return
				}
				record.Dropped = p.dropped.Swap(0)
				if err := encoder.Encode(record); err != nil {
					log.Printf("mctp-probe: cannot write observation: %v", err)
					return
				}
			}
			log.Printf("mctp-probe: capture limit reached (%d records)", maxRecords)
		}()
		return nil
	}); err != nil {
		return err
	}
	if err := s.OnClose(func() error { close(p.events); worker.Wait(); return nil }); err != nil {
		return err
	}
	return s.Attach()
}

func init() {
	if err := native.RegisterSetup("nico-mctp-probe", []string{"addr-19", "addr-32"}, setup); err != nil {
		log.Fatal(err)
	}
}
func main() {
	if err := native.WriteDescriptor(os.Stdout); err != nil {
		log.Fatal(err)
	}
}
