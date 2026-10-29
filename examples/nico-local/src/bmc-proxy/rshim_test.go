// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: Apache-2.0
package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/nvidia-dev/vmctl/internal/installermedia"
)

func rshimTestInstaller(t *testing.T, payload string) *rshimInstaller {
	t.Helper()
	pin := []byte(fmt.Sprintf(`{"sha256":"%x"}`, sha256.Sum256([]byte(payload))))
	r, err := newRshimInstaller(t.TempDir(), pin, http.DefaultClient)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(r.close)
	return r
}

func waitRshim(t *testing.T, r *rshimInstaller) {
	t.Helper()
	select {
	case <-r.done:
	case <-time.After(5 * time.Second):
		t.Fatal("RShim test worker did not finish")
	}
}

func TestRshimRequiresInstalledOSReadyMarker(t *testing.T) {
	for _, test := range []struct {
		name, text    string
		ready, failed bool
	}{
		{"transfer alone", "Pushing bfb + cfg\n", false, false},
		{"installer reboot", " INFO[MISC]: Rebooting...\n", false, false},
		{"shell echo", "echo INFO[MISC]: DPU is ready\n", false, false},
		{"ready", " INFO[MISC]: DPU is ready\n", true, false},
		{"critical with zero exit", " INFO[MISC]: CRITICAL ERROR: disk full\n", false, true},
		{"failed despite old ready", " INFO[MISC]: DPU is ready\n ERR[MISC]: write failed\n", false, true},
	} {
		t.Run(test.name, func(t *testing.T) {
			ready, err := rshimBootLog(strings.NewReader(test.text))
			if ready != test.ready || (err != nil) != test.failed {
				t.Fatalf("ready=%v error=%v", ready, err)
			}
		})
	}
}

func TestRshimWrongBFBNeverReachesDevice(t *testing.T) {
	r := rshimTestInstaller(t, "expected vendor bytes")
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, "a raw disk renamed as a BFB")
	}))
	defer server.Close()
	called := false
	r.run = func(context.Context, string, string, string) error { called = true; return nil }
	if _, err := r.start(dpfSelection{bfbURL: server.URL, configURL: "config/1"}, []byte("DPF_CONFIG=yes\n")); err != nil {
		t.Fatal(err)
	}
	waitRshim(t, r)
	if called || r.status().Phase != "failed" {
		t.Fatalf("called=%v status=%+v", called, r.status())
	}
	if _, err := os.Stat(filepath.Join(r.root, "stock.bfb")); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("unverified BFB was published: %v", err)
	}
}

func TestRshimPreservesBFBAndDPFConfiguration(t *testing.T) {
	const payload = "unchanged vendor BFB"
	const config = "DPF_GENERATED_SECRET='private value'\nbfb_modify_os() { :; }\n"
	r := rshimTestInstaller(t, payload)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, payload)
	}))
	defer server.Close()
	r.run = func(_ context.Context, image, cfg, _ string) error {
		for path, expected := range map[string]string{image: payload, cfg: config} {
			actual, err := os.ReadFile(path)
			if err != nil || string(actual) != expected {
				return fmt.Errorf("input changed: %s: %w", path, err)
			}
		}
		return nil
	}
	selection := dpfSelection{bfbURL: server.URL, configURL: "config/1"}
	initial, err := r.start(selection, []byte(config))
	if err != nil {
		t.Fatal(err)
	}
	waitRshim(t, r)
	if r.status().Phase != "booted" {
		t.Fatalf("status=%+v", r.status())
	}
	duplicate, err := r.start(selection, []byte(config))
	if err != nil || duplicate.RequestID != initial.RequestID || duplicate.Phase != "booted" {
		t.Fatalf("duplicate request restarted installation: %+v %v", duplicate, err)
	}
	journal, err := os.ReadFile(filepath.Join(r.root, "installation.json"))
	if err != nil || strings.Contains(string(journal), "private value") {
		t.Fatalf("journal exposed configuration: %v", err)
	}
}

func TestRshimSerializesInstallationsAndCancelsWorker(t *testing.T) {
	r := rshimTestInstaller(t, "vendor bytes")
	if err := os.WriteFile(filepath.Join(r.root, "stock.bfb"), []byte("vendor bytes"), 0600); err != nil {
		t.Fatal(err)
	}
	entered := make(chan struct{})
	r.run = func(ctx context.Context, _, _, _ string) error {
		close(entered)
		<-ctx.Done()
		return ctx.Err()
	}
	if _, err := r.start(dpfSelection{configURL: "config/1"}, []byte("one")); err != nil {
		t.Fatal(err)
	}
	select {
	case <-entered:
	case <-time.After(5 * time.Second):
		t.Fatal("worker did not start")
	}
	if duplicate, err := r.start(dpfSelection{configURL: "config/1"}, []byte("one")); err != nil || duplicate.Phase != "installing" {
		t.Fatalf("active identical request was not deduplicated: %+v %v", duplicate, err)
	}
	if _, err := r.start(dpfSelection{configURL: "config/2"}, []byte("two")); err == nil {
		t.Fatal("allowed overlapping writes to the same RShim device")
	}
	r.close()
	if r.status().Phase != "failed" {
		t.Fatalf("cancelled installation status=%+v", r.status())
	}
}

func TestRshimCloseRejectsRequestsInEveryCompletedState(t *testing.T) {
	for _, phase := range []string{"waiting", "failed", "booted"} {
		t.Run(phase, func(t *testing.T) {
			r := rshimTestInstaller(t, "vendor bytes")
			if err := os.WriteFile(filepath.Join(r.root, "stock.bfb"), []byte("vendor bytes"), 0600); err != nil {
				t.Fatal(err)
			}
			attempts := 0
			r.run = func(context.Context, string, string, string) error {
				attempts++
				if phase == "failed" {
					return errors.New("installation failed")
				}
				return nil
			}
			selection, config := dpfSelection{configURL: "config/1"}, []byte("one")
			if phase != "waiting" {
				if _, err := r.start(selection, config); err != nil {
					t.Fatal(err)
				}
				waitRshim(t, r)
			}
			before := r.status()
			r.close()
			r.close()
			for _, request := range []dpfSelection{selection, {configURL: "config/2"}} {
				if _, err := r.start(request, config); err == nil || !strings.Contains(err.Error(), "closed") {
					t.Fatalf("closed installer accepted request: %v", err)
				}
			}
			wantAttempts := 1
			if phase == "waiting" {
				wantAttempts = 0
			}
			if attempts != wantAttempts || r.status() != before {
				t.Fatalf("closed installer changed: attempts=%d status=%+v", attempts, r.status())
			}
		})
	}
}

func TestRshimCloseSealsInstallerBeforeWaitingForWorker(t *testing.T) {
	r := rshimTestInstaller(t, "vendor bytes")
	if err := os.WriteFile(filepath.Join(r.root, "stock.bfb"), []byte("vendor bytes"), 0600); err != nil {
		t.Fatal(err)
	}
	entered, cancelled := make(chan struct{}), make(chan struct{})
	release := make(chan struct{}, 1)
	defer close(release)
	r.run = func(ctx context.Context, _, _, _ string) error {
		close(entered)
		<-ctx.Done()
		close(cancelled)
		<-release
		return ctx.Err()
	}
	selection, config := dpfSelection{configURL: "config/1"}, []byte("one")
	if _, err := r.start(selection, config); err != nil {
		t.Fatal(err)
	}
	select {
	case <-entered:
	case <-time.After(5 * time.Second):
		t.Fatal("worker did not start")
	}
	closed := make(chan struct{}, 2)
	for range 2 {
		go func() { r.close(); closed <- struct{}{} }()
	}
	select {
	case <-cancelled:
	case <-time.After(5 * time.Second):
		t.Fatal("close did not cancel the worker")
	}
	if _, err := r.start(selection, config); err == nil || !strings.Contains(err.Error(), "closed") {
		t.Errorf("closing installer accepted an active duplicate: %v", err)
	}
	release <- struct{}{}
	for range 2 {
		select {
		case <-closed:
		case <-time.After(5 * time.Second):
			t.Fatal("close did not join the cancelled worker")
		}
	}
	if r.status().Phase != "failed" {
		t.Fatalf("cancelled installation status=%+v", r.status())
	}
}

func TestRshimIdenticalRequestRetriesFailedInstallation(t *testing.T) {
	for _, persistedPhase := range []string{"", "failed", "installing", "waiting"} {
		t.Run("recovered_phase_"+persistedPhase, func(t *testing.T) {
			r := rshimTestInstaller(t, "vendor bytes")
			if err := os.WriteFile(filepath.Join(r.root, "stock.bfb"), []byte("vendor bytes"), 0600); err != nil {
				t.Fatal(err)
			}
			attempts := 0
			r.run = func(context.Context, string, string, string) error {
				attempts++
				return errors.New("interrupted installation")
			}
			selection, config := dpfSelection{configURL: "config/1"}, []byte("DPF_CONFIG=yes\n")
			initial, err := r.start(selection, config)
			if err != nil {
				t.Fatal(err)
			}
			waitRshim(t, r)
			if persistedPhase != "" {
				// Simulate the durable journal left by a stopped or crashed BMC.
				job := r.status()
				job.Phase, job.Error = persistedPhase, ""
				if persistedPhase == "failed" {
					job.Error = "interrupted installation"
				}
				raw, err := json.Marshal(job)
				if err != nil {
					t.Fatal(err)
				}
				if err := os.WriteFile(filepath.Join(r.root, "installation.json"), raw, 0600); err != nil {
					t.Fatal(err)
				}
				r, err = newRshimInstaller(r.root, []byte(fmt.Sprintf(`{"sha256":%q}`, r.digest)), http.DefaultClient)
				if err != nil {
					t.Fatal(err)
				}
				t.Cleanup(r.close)
			}
			if r.status().Phase != "failed" {
				t.Fatalf("expected a retryable failure: %+v", r.status())
			}
			r.run = func(context.Context, string, string, string) error { attempts++; return nil }
			retry, err := r.start(selection, config)
			if err != nil || retry.RequestID != initial.RequestID || retry.Phase != "installing" || retry.Error != "" {
				t.Fatalf("identical request did not start a fresh attempt: %+v %v", retry, err)
			}
			waitRshim(t, r)
			if attempts != 2 || r.status().Phase != "booted" {
				t.Fatalf("attempts=%d status=%+v", attempts, r.status())
			}
			// A repeated HTTP submission after success must not reflash the DPU.
			duplicate, err := r.start(selection, config)
			if err != nil || duplicate.Phase != "booted" || attempts != 2 {
				t.Fatalf("completed request was not idempotent: %+v %v attempts=%d", duplicate, err, attempts)
			}
		})
	}
}

func TestRshimBMCRecoveryDoesNotReuseStaleBootSuccess(t *testing.T) {
	r := rshimTestInstaller(t, "vendor bytes")
	job := installermedia.Status{RequestID: strings.Repeat("a", 32), Phase: "installing"}
	raw, err := json.Marshal(job)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(r.root, "installation.json"), raw, 0600); err != nil {
		t.Fatal(err)
	}
	recovered, err := newRshimInstaller(r.root, []byte(fmt.Sprintf(`{"sha256":%q}`, r.digest)), http.DefaultClient)
	if err != nil {
		t.Fatal(err)
	}
	if recovered.status().Phase != "failed" || recovered.done != nil {
		t.Fatalf("recovery resumed an interrupted install: %+v", recovered.status())
	}
}

func TestRshimFailedJournalWriteDoesNotAcceptRetry(t *testing.T) {
	r := rshimTestInstaller(t, "vendor bytes")
	journal := filepath.Join(r.root, "installation.json.new")
	if err := os.Mkdir(journal, 0700); err != nil {
		t.Fatal(err)
	}
	for attempt := 0; attempt < 2; attempt++ {
		if _, err := r.start(dpfSelection{configURL: "config/1"}, []byte("config")); err == nil {
			t.Fatal("accepted an installation with no durable journal")
		}
	}
	if r.done != nil || r.status().Phase != "waiting" {
		t.Fatal("failed persistence left a phantom installation")
	}
}

func TestProvisioningConfigLimitsByBackend(t *testing.T) {
	for _, test := range []struct {
		name     string
		rshim    bool
		size     int
		accepted bool
	}{
		{"legacy bound", false, maxBFCfgBytes, true},
		{"legacy oversize", false, maxBFCfgBytes + 1, false},
		{"stock platform config", true, maxBFCfgBytes + 1, true},
		{"stock bound", true, maxRshimConfigBytes, true},
		{"stock oversize", true, maxRshimConfigBytes + 1, false},
	} {
		t.Run(test.name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				fmt.Fprint(w, strings.Repeat("x", test.size))
			}))
			defer server.Close()
			p := &proxy{client: http.DefaultClient}
			if test.rshim {
				p.rshim = &rshimInstaller{}
			}
			config, err := p.fetchProvisioningConfig(context.Background(), dpfSelection{configURL: server.URL})
			if (err == nil) != test.accepted || (err == nil && len(config) != test.size) {
				t.Fatalf("length=%d error=%v", len(config), err)
			}
		})
	}
}

func TestRshimSimpleUpdateUsesVendorInstallerAndBMCAuthentication(t *testing.T) {
	for _, authorized := range []bool{false, true} {
		t.Run(fmt.Sprint(authorized), func(t *testing.T) {
			r := rshimTestInstaller(t, "vendor bytes")
			p := &proxy{rshim: r, instance: instance{mediaAddress: "127.0.0.1:18543"}}
			var called bool
			r.run = func(context.Context, string, string, string) error { called = true; return nil }
			p.client = &http.Client{Transport: roundTripFunc(func(req *http.Request) (*http.Response, error) {
				code, body := http.StatusOK, ""
				switch req.Method + " " + req.URL.Path {
				case "GET " + systemPath:
					if req.Header.Get("Authorization") != "Basic example" {
						t.Error("BMC credentials were not forwarded")
					}
					if authorized {
						body = `{ "Id": "Bluefield" }`
					} else {
						code = http.StatusUnauthorized
					}
				case "GET /bfb/bfcfg/node/bf.cfg":
					if !authorized {
						t.Error("downloaded configuration before BMC authorization")
					}
					body = "DPF_CONFIG=yes\n"
				case "GET /bfb/nico.bfb":
					if !authorized {
						t.Error("downloaded BFB before BMC authorization")
					}
					body = "vendor bytes"
				default:
					t.Errorf("unexpected BMC media or reset operation: %s %s", req.Method, req.URL.Path)
					code = http.StatusNotFound
				}
				return &http.Response{StatusCode: code, Status: fmt.Sprint(code), Header: make(http.Header), Body: io.NopCloser(strings.NewReader(body))}, nil
			})}
			r.client = p.client
			body := `{"Targets":["/redfish/v1/UpdateService/FirmwareInventory/DPU_OS"],"TransferProtocol":"HTTP","ImageURI":"192.168.50.250:30085/bfb/??nico.bfb,bfcfg/node/bf.cfg?/bfb-to-install"}`
			req := httptest.NewRequest(http.MethodPost, simpleUpdatePath, strings.NewReader(body))
			req.Header.Set("Authorization", "Basic example")
			response := httptest.NewRecorder()
			err := p.serveHTTP(response, req)
			if !authorized {
				if err == nil || called || r.status().Phase != "waiting" {
					t.Fatalf("unauthorized installation: %v", err)
				}
				return
			}
			if err != nil || response.Code != http.StatusAccepted || response.Header().Get("Location") != installTaskPath {
				t.Fatalf("SimpleUpdate response %d: %v", response.Code, err)
			}
			waitRshim(t, r)
			if !called || installTask(r.status())["TaskState"] != "Completed" {
				t.Fatal("vendor installation did not complete the Redfish task")
			}
		})
	}
}
