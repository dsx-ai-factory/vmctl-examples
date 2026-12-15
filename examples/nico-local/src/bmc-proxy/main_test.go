// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/NVIDIA/vmctl/internal/installermedia"
)

type roundTripFunc func(*http.Request) (*http.Response, error)

func TestInstanceRangeDiagnostic(t *testing.T) {
	_, err := instanceFor("9")
	want := `invalid Redfish instance "9": expected an integer from 1 through 8`
	if err == nil || err.Error() != want {
		t.Fatalf("instance diagnostic = %v, want %q", err, want)
	}
}

func TestInstanceInventory(t *testing.T) {
	for number := 1; number <= 8; number++ {
		got, err := instanceFor(fmt.Sprint(number))
		if err != nil {
			t.Fatal(err)
		}
		want := instance{
			listenAddress: ":443",
			pfMAC:         fmt.Sprintf("02:00:00:%02x:00:02", number),
		}
		if got != want {
			t.Fatalf("instance %d: got %+v, want %+v", number, got, want)
		}
	}
	for _, invalid := range []string{"", "0", "9", "-1", "01", "one"} {
		if _, err := instanceFor(invalid); err == nil {
			t.Fatalf("accepted instance %q", invalid)
		}
	}
}

func (f roundTripFunc) RoundTrip(request *http.Request) (*http.Response, error) {
	return f(request)
}

func TestRedfishSessionTokenSurvivesProxy(t *testing.T) {
	t.Parallel()
	const sessions = "/redfish/v1/SessionService/Sessions"
	const session = sessions + "/fixture"
	const token = "fixture-session-token"
	p := &proxy{client: &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		headers := make(http.Header)
		headers.Set("Content-Type", "application/json")
		status, body := http.StatusOK, `{"Id":"fixture"}`
		switch request.Method + " " + request.URL.Path {
		case http.MethodPost + " " + sessions:
			status = http.StatusCreated
			headers.Set("Location", session)
			headers.Set("X-Auth-Token", token)
		case http.MethodGet + " " + session, http.MethodDelete + " " + session:
			if request.Header.Get("X-Auth-Token") != token {
				t.Error("session token was not forwarded to the BMC")
				status = http.StatusUnauthorized
			} else if request.Method == http.MethodDelete {
				status, body = http.StatusNoContent, ""
			}
		default:
			t.Errorf("unexpected upstream request: %s %s", request.Method, request.URL.Path)
			status = http.StatusNotFound
		}
		return &http.Response{StatusCode: status, Header: headers, Body: io.NopCloser(strings.NewReader(body))}, nil
	})}}
	created := httptest.NewRecorder()
	p.ServeHTTP(created, httptest.NewRequest(http.MethodPost, sessions, strings.NewReader(`{"UserName":"fixture","Password":"fixture"}`)))
	if created.Code != http.StatusCreated || created.Header().Get("Location") != session {
		t.Fatalf("session creation: status=%d location=%q", created.Code, created.Header().Get("Location"))
	}
	if created.Header().Get("X-Auth-Token") != token {
		t.Fatal("proxy discarded the BMC session token")
	}
	for _, method := range []string{http.MethodGet, http.MethodDelete} {
		request := httptest.NewRequest(method, created.Header().Get("Location"), nil)
		request.Header.Set("X-Auth-Token", created.Header().Get("X-Auth-Token"))
		response := httptest.NewRecorder()
		p.ServeHTTP(response, request)
		want := http.StatusOK
		if method == http.MethodDelete {
			want = http.StatusNoContent
		}
		if response.Code != want {
			t.Fatalf("session %s: status=%d, want %d", method, response.Code, want)
		}
	}
}

func TestDPFProvisioningSelection(t *testing.T) {
	t.Parallel()
	valid := `{"Targets":["/redfish/v1/UpdateService/FirmwareInventory/DPU_OS"],"TransferProtocol":"HTTP","ImageURI":"192.168.50.250:30085/bfb/??nico.bfb,bfcfg/node/bf.cfg?/bfb-to-install"}`
	want := dpfSelection{
		bfbURL:    "http://192.168.50.250:30085/bfb/nico.bfb",
		configURL: "http://192.168.50.250:30085/bfb/bfcfg/node/bf.cfg",
	}
	got, selected, err := dpfProvisioningSelection([]byte(valid))
	if err != nil {
		t.Fatalf("dpfProvisioningSelection() error = %v", err)
	}
	if !selected || got != want {
		t.Fatalf("dpfProvisioningSelection() = %#v, %t; want %#v, true", got, selected, want)
	}
}

func TestDPFProvisioningSelectionIgnoresOtherFirmware(t *testing.T) {
	t.Parallel()
	body := `{"Targets":["/redfish/v1/UpdateService/FirmwareInventory/BMC"],"TransferProtocol":"HTTPS","ImageURI":"example.test/fw"}`
	got, selected, err := dpfProvisioningSelection([]byte(body))
	if err != nil {
		t.Fatalf("dpfProvisioningSelection() error = %v", err)
	}
	if selected || got != (dpfSelection{}) {
		t.Fatalf("dpfProvisioningSelection() = %#v, %t; want empty, false", got, selected)
	}
}

func TestDPFProvisioningSelectionRejectsInvalidRequests(t *testing.T) {
	t.Parallel()
	tests := []string{
		`{}`,
		`{"Targets":["/redfish/v1/UpdateService/FirmwareInventory/DPU_OS"],"TransferProtocol":"HTTPS","ImageURI":"192.168.50.250:30085/bfb/??nico.bfb,bfcfg/node/bf.cfg?/bfb-to-install"}`,
		`{"Targets":["/redfish/v1/UpdateService/FirmwareInventory/DPU_OS"],"TransferProtocol":"HTTP","ImageURI":"evil.test/bfb/??nico.bfb,bfcfg/node/bf.cfg?/bfb-to-install"}`,
		`{"Targets":["/redfish/v1/UpdateService/FirmwareInventory/DPU_OS"],"TransferProtocol":"HTTP","ImageURI":"192.168.50.250:30085/bfb/??nico.bfb,bfcfg/../bf.cfg?/bfb-to-install"}`,
		`{"Targets":["/redfish/v1/UpdateService/FirmwareInventory/DPU_OS","/redfish/v1/UpdateService/FirmwareInventory/BMC"],"TransferProtocol":"HTTP","ImageURI":"192.168.50.250:30085/bfb/??nico.bfb,bfcfg/node/bf.cfg?/bfb-to-install"}`,
	}
	for index, body := range tests {
		body := body
		t.Run(fmt.Sprintf("case-%d", index), func(t *testing.T) {
			t.Parallel()
			if got, selected, err := dpfProvisioningSelection([]byte(body)); err == nil && selected {
				t.Fatalf("dpfProvisioningSelection() = %#v, true, nil; want rejection", got)
			}
		})
	}
}

func TestCompletedInstallTaskMatchesDPFTaskContract(t *testing.T) {
	t.Parallel()
	task := installTask(installermedia.Status{Phase: "booted"})
	if task["@odata.id"] != installTaskPath || task["Id"] != "nico-dpf-install" ||
		task["TaskState"] != "Completed" || task["TaskStatus"] != "OK" ||
		task["PercentComplete"] != 100 {
		t.Fatalf("completed task = %#v", task)
	}
}

func TestSafeRelativePath(t *testing.T) {
	t.Parallel()
	for _, path := range []string{"nico.bfb", "bfcfg/node-1/bf.cfg", "a_B-C.1/d"} {
		if !safeRelativePath(path) {
			t.Errorf("safeRelativePath(%q) = false, want true", path)
		}
	}
	for _, path := range []string{"", "/absolute", "a//b", "a/../b", "a?b", "påth"} {
		if safeRelativePath(path) {
			t.Errorf("safeRelativePath(%q) = true, want false", path)
		}
	}
}

func TestSystemDoesNotClaimBootBeforeInstallation(t *testing.T) {
	p := &proxy{rshim: &rshimInstaller{},
		client: &http.Client{Transport: roundTripFunc(func(*http.Request) (*http.Response, error) {
			return &http.Response{StatusCode: 200, Header: make(http.Header), Body: io.NopCloser(strings.NewReader(`{"PowerState":"On"}`))}, nil
		})}}
	response := httptest.NewRecorder()
	if err := p.serveHTTP(response, httptest.NewRequest(http.MethodGet, systemPath, nil)); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(response.Body.String(), "OsIsRunning") {
		t.Fatal("powered-on VM was reported as a booted DPU OS")
	}
}

func TestLocalBackendDoesNotRequireNeighbors(t *testing.T) {
	p := &proxy{}
	got, err := p.upstreamURL(context.Background(), "/redfish/v1/Systems/Bluefield?x=1")
	if err != nil || got.String() != "https://127.0.0.1:8443/redfish/v1/Systems/Bluefield?x=1" {
		t.Fatalf("local backend: %v %v", got, err)
	}
}
