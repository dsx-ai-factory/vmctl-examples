// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT

// bmc-proxy supplies the Redfish firmware behavior that the virtual BMC cannot
// model itself. It otherwise forwards requests to the BMC unchanged.
package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/NVIDIA/vmctl/internal/installermedia"
)

const (
	ndfPath              = "/redfish/v1/Chassis/Card1/NetworkAdapters/NvidiaNetworkAdapter/NetworkDeviceFunctions/eth0f0"
	systemPath           = "/redfish/v1/Systems/Bluefield"
	simpleUpdatePath     = "/redfish/v1/UpdateService/Actions/UpdateService.SimpleUpdate"
	installTaskPath      = "/redfish/v1/TaskService/Tasks/nico-dpf-install"
	dpfOSTarget          = "redfish/v1/UpdateService/FirmwareInventory/DPU_OS"
	dpfBFBRegistry       = "192.168.50.250:30085"
	maxSimpleUpdateBytes = 64 * 1024
)

var responseHeaders = []string{
	"Accept-Ranges", "Allow", "Cache-Control", "Content-Encoding",
	"Content-Range", "Content-Type", "Docker-Content-Digest",
	"Docker-Distribution-Api-Version", "ETag", "Last-Modified", "Link",
	"Location", "Retry-After", "X-Auth-Token",
}

type instance struct {
	listenAddress string
	pfMAC         string
}

func instanceFor(value string) (instance, error) {
	number, err := strconv.Atoi(value)
	if err != nil {
		return instance{}, fmt.Errorf("invalid Redfish instance %q: %w", value, err)
	}
	if number < 1 || number > 8 || strconv.Itoa(number) != value {
		return instance{}, fmt.Errorf("invalid Redfish instance %q: expected an integer from 1 through 8", value)
	}
	return instance{
		listenAddress: ":443",
		pfMAC:         fmt.Sprintf("02:00:00:%02x:00:02", number),
	}, nil
}

type proxy struct {
	instance  instance
	client    *http.Client
	rshim     *rshimInstaller
	installMu sync.Mutex
}

type dpfSelection struct {
	bfbURL    string
	configURL string
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		log.Printf("bmc-proxy: %v", err)
		os.Exit(1)
	}
}

func run(args []string) error {
	if len(args) != 3 {
		return errors.New("usage: bmc-proxy INSTANCE CERT KEY")
	}
	selected, err := instanceFor(args[0])
	if err != nil {
		return err
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil // Lab endpoints are reached directly, including scoped IPv6.
	transport.TLSClientConfig = &tls.Config{
		MinVersion:         tls.VersionTLS12,
		InsecureSkipVerify: true, // #nosec G402 -- The isolated example BMC uses a self-signed certificate; upstreamURL selects the local backend.
	}
	handler := &proxy{
		instance: selected,
		client:   &http.Client{Transport: transport, Timeout: 120 * time.Second},
	}
	pin, err := os.ReadFile("/usr/share/nico-local/rshim/stock-bfb.json")
	if err != nil {
		return fmt.Errorf("read stock BFB pin: %w", err)
	}
	handler.rshim, err = newRshimInstaller(filepath.Join("/var/lib/nico-local/rshim", args[0]), pin, handler.client)
	if err != nil {
		return err
	}
	defer handler.rshim.close()
	redfishServer := &http.Server{
		Addr:              selected.listenAddress,
		Handler:           handler,
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       130 * time.Second,
		WriteTimeout:      130 * time.Second,
		IdleTimeout:       30 * time.Second,
		TLSConfig:         &tls.Config{MinVersion: tls.VersionTLS12},
	}
	return normalizeServeError("serve Redfish compatibility endpoint", redfishServer.ListenAndServeTLS(args[1], args[2]))
}

func normalizeServeError(operation string, err error) error {
	if errors.Is(err, http.ErrServerClosed) {
		return nil
	}
	return fmt.Errorf("%s: %w", operation, err)
}

func (p *proxy) ServeHTTP(response http.ResponseWriter, request *http.Request) {
	if err := p.serveHTTP(response, request); err != nil {
		log.Printf("bmc-proxy request failed: %v", err)
		writeJSONError(response, http.StatusBadGateway, "virtual BMC request failed")
	}
}

func (p *proxy) serveHTTP(response http.ResponseWriter, request *http.Request) error {
	requestPath := request.URL.Path
	if request.Method == http.MethodGet && requestPath == installTaskPath {
		status := p.rshim.status()
		if status.RequestID == "" {
			http.NotFound(response, request)
			return nil
		}
		return writeJSON(response, http.StatusOK, installTask(status))
	}
	if request.Method == http.MethodGet && requestPath == ndfPath {
		body := map[string]any{
			"@odata.id":   ndfPath,
			"@odata.type": "#NetworkDeviceFunction.v1_7_0.NetworkDeviceFunction",
			"Id":          "eth0f0", "Name": "NetworkDeviceFunction",
			"NetDevFuncType": "Ethernet",
			"Ethernet":       map[string]any{"MACAddress": p.instance.pfMAC, "MTUSize": 1500},
		}
		return writeJSON(response, http.StatusOK, body)
	}

	requestBody, err := readRequestBody(request, requestPath == simpleUpdatePath)
	if err != nil {
		writeJSONError(response, http.StatusBadRequest, err.Error())
		return nil
	}
	upstream, err := p.upstreamURL(request.Context(), request.URL.RequestURI())
	if err != nil {
		return err
	}

	if request.Method == http.MethodPost && requestPath == simpleUpdatePath {
		selection, selected, parseErr := dpfProvisioningSelection(requestBody)
		if parseErr != nil {
			writeJSONError(response, http.StatusBadRequest, parseErr.Error())
			return nil
		}
		if selected {
			p.installMu.Lock()
			defer p.installMu.Unlock()
			// The backend handles installation itself, so retain the BMC's
			// credential check before downloading or writing any boot data.
			var system map[string]any
			if err := p.mediaCall(request.Context(), upstream, request.Header, http.MethodGet, systemPath, nil, &system); err != nil {
				return fmt.Errorf("authorize RShim installation through the BMC: %w", err)
			}
			config, err := p.fetchProvisioningConfig(request.Context(), selection)
			if err != nil {
				return err
			}
			status, err := p.rshim.start(selection, config)
			if err != nil {
				return err
			}
			response.Header().Set("Location", installTaskPath)
			return writeJSON(response, http.StatusAccepted, installTask(status))
		}
	}

	upstreamResponse, err := p.do(request.Context(), request.Method, upstream, request.Header, requestBody)
	if err != nil {
		return err
	}
	defer func() {
		if closeErr := upstreamResponse.Body.Close(); closeErr != nil {
			log.Printf("bmc-proxy: close upstream response: %v", closeErr)
		}
	}()
	body, err := io.ReadAll(upstreamResponse.Body)
	if err != nil {
		return fmt.Errorf("read virtual BMC response: %w", err)
	}
	if request.Method == http.MethodGet && requestPath == systemPath && upstreamResponse.StatusCode == http.StatusOK {
		var system map[string]any
		if err := json.Unmarshal(body, &system); err != nil {
			return fmt.Errorf("decode virtual BMC system inventory: %w", err)
		}
		status := p.rshim.status()
		bootState := "OsStarting"
		if status.Phase == "booted" {
			bootState = "OsIsRunning"
		} else if status.Phase == "installing" {
			bootState = "FirmwareUpdateInProgress"
		} else if status.RequestID == "" || status.Phase == "failed" {
			bootState = "Invalid"
		}
		system["BootProgress"] = map[string]string{"OemLastState": bootState}
		body, err = json.Marshal(system)
		if err != nil {
			return fmt.Errorf("encode virtual BMC system inventory: %w", err)
		}
		upstreamResponse.Header.Set("Content-Type", "application/json")
	}
	copyResponse(response, upstreamResponse.StatusCode, upstreamResponse.Header, body)
	return nil
}

func installTask(status installermedia.Status) map[string]any {
	state, health, percent := "Running", "OK", 0
	message := "DPU installation: " + status.Phase
	if status.Phase == "booted" {
		state, percent = "Completed", 100
	} else if status.Phase == "failed" {
		state, health = "Exception", "Critical"
		message += "; " + status.Error
	}
	return map[string]any{
		"@odata.id":       installTaskPath,
		"@odata.type":     "#Task.v1_10_0.Task",
		"Id":              "nico-dpf-install",
		"Name":            "DPF BFB Install Task",
		"PercentComplete": percent,
		"TaskState":       state,
		"TaskStatus":      health,
		"Messages": []map[string]string{{
			"Message":  message,
			"Severity": health,
		}},
	}
}

func (p *proxy) fetchProvisioningConfig(ctx context.Context, selection dpfSelection) ([]byte, error) {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, selection.configURL, nil)
	if err != nil {
		return nil, fmt.Errorf("create bf.cfg request: %w", err)
	}
	response, err := p.client.Do(request)
	if err != nil {
		return nil, fmt.Errorf("fetch DPF bf.cfg: %w", err)
	}
	defer func() {
		if closeErr := response.Body.Close(); closeErr != nil {
			log.Printf("bmc-proxy: close bf.cfg response: %v", closeErr)
		}
	}()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return nil, fmt.Errorf("fetch DPF bf.cfg: registry returned %s", response.Status)
	}
	const limit = maxRshimConfigBytes
	config, err := io.ReadAll(io.LimitReader(response.Body, int64(limit)+1))
	if err != nil {
		return nil, fmt.Errorf("read DPF bf.cfg: %w", err)
	}
	if len(config) == 0 || len(config) > limit {
		return nil, fmt.Errorf("DPF bf.cfg length must be 1 through %d bytes; found %d", limit, len(config))
	}
	return config, nil
}

func readRequestBody(request *http.Request, limited bool) ([]byte, error) {
	if request.Body == nil {
		return nil, nil
	}
	defer func() {
		if err := request.Body.Close(); err != nil {
			log.Printf("bmc-proxy: close request body: %v", err)
		}
	}()
	reader := io.Reader(request.Body)
	if limited {
		if request.ContentLength > maxSimpleUpdateBytes {
			return nil, errors.New("SimpleUpdate request is too large")
		}
		reader = io.LimitReader(request.Body, maxSimpleUpdateBytes+1)
	}
	body, err := io.ReadAll(reader)
	if err != nil {
		return nil, fmt.Errorf("read request body: %w", err)
	}
	if limited && len(body) > maxSimpleUpdateBytes {
		return nil, errors.New("SimpleUpdate request is too large")
	}
	return body, nil
}

func (p *proxy) upstreamURL(ctx context.Context, requestURI string) (*url.URL, error) {
	upstream, err := url.Parse("https://127.0.0.1:8443" + requestURI)
	if err != nil {
		return nil, fmt.Errorf("construct virtual BMC URL: %w", err)
	}
	if err := ctx.Err(); err != nil {
		return nil, fmt.Errorf("resolve virtual BMC endpoint: %w", err)
	}
	return upstream, nil
}

func (p *proxy) mediaCall(ctx context.Context, upstream *url.URL, headers http.Header, method, path string, input, output any) (result error) {
	var body []byte
	if input != nil {
		var err error
		body, err = json.Marshal(input)
		if err != nil {
			return fmt.Errorf("encode media boot request: %w", err)
		}
	}
	endpoint := *upstream
	endpoint.Path, endpoint.RawQuery = path, ""
	response, err := p.do(ctx, method, &endpoint, headers, body)
	if err != nil {
		return err
	}
	defer func() {
		if err := response.Body.Close(); err != nil {
			result = errors.Join(result, fmt.Errorf("close media boot response: %w", err))
		}
	}()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return fmt.Errorf("select DPU installer media: virtual BMC returned %s", response.Status)
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, 65537))
	if err != nil {
		return fmt.Errorf("read media boot response: %w", err)
	}
	if len(raw) > 65536 {
		return errors.New("media boot response exceeds 64 KiB")
	}
	if err := json.Unmarshal(raw, output); err != nil {
		return fmt.Errorf("decode media boot response: %w", err)
	}
	return nil
}

func (p *proxy) do(ctx context.Context, method string, upstream *url.URL, headers http.Header, body []byte) (*http.Response, error) {
	request, err := http.NewRequestWithContext(ctx, method, upstream.String(), bytes.NewReader(body)) // #nosec G704 -- upstreamURL fixes the origin to the local BMC backend; only the request path is forwarded.
	if err != nil {
		return nil, fmt.Errorf("create virtual BMC request: %w", err)
	}
	copyRequestHeaders(request.Header, headers)
	response, err := p.client.Do(request) // #nosec G704 -- The target is the local BMC backend, not a client-selected URL origin.
	if err != nil {
		return nil, fmt.Errorf("send virtual BMC request: %w", err)
	}
	return response, nil
}

func copyRequestHeaders(destination, source http.Header) {
	for name, values := range source {
		switch strings.ToLower(name) {
		case "accept-encoding", "connection", "content-length", "host", "transfer-encoding":
			continue
		}
		for _, value := range values {
			destination.Add(name, value)
		}
	}
}

func copyResponse(response http.ResponseWriter, status int, headers http.Header, body []byte) {
	for _, name := range responseHeaders {
		for _, value := range headers.Values(name) {
			response.Header().Add(name, value)
		}
	}
	response.Header().Set("Content-Length", fmt.Sprintf("%d", len(body)))
	response.Header().Set("Connection", "close")
	response.WriteHeader(status)
	if _, err := response.Write(body); err != nil {
		log.Printf("bmc-proxy: write response: %v", err)
	}
}

func writeJSON(response http.ResponseWriter, status int, value any) error {
	body, err := json.Marshal(value)
	if err != nil {
		return fmt.Errorf("encode response: %w", err)
	}
	response.Header().Set("Content-Type", "application/json")
	response.Header().Set("Content-Length", fmt.Sprintf("%d", len(body)))
	response.WriteHeader(status)
	if _, err := response.Write(body); err != nil {
		return fmt.Errorf("write response: %w", err)
	}
	return nil
}

func writeJSONError(response http.ResponseWriter, status int, message string) {
	if err := writeJSON(response, status, map[string]string{"error": message}); err != nil {
		log.Printf("bmc-proxy: write error response: %v", err)
	}
}

func dpfProvisioningSelection(body []byte) (dpfSelection, bool, error) {
	var request struct {
		Targets          []string `json:"Targets"`
		TransferProtocol string   `json:"TransferProtocol"`
		ImageURI         string   `json:"ImageURI"`
	}
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&request); err != nil {
		return dpfSelection{}, false, fmt.Errorf("decode SimpleUpdate request: %w", err)
	}
	if len(request.Targets) == 0 {
		return dpfSelection{}, false, nil
	}
	normalized := make([]string, len(request.Targets))
	for index, target := range request.Targets {
		normalized[index] = strings.TrimLeft(target, "/")
	}
	found := false
	for _, target := range normalized {
		found = found || target == dpfOSTarget
	}
	if !found {
		return dpfSelection{}, false, nil
	}
	if len(normalized) != 1 || normalized[0] != dpfOSTarget {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate must have exactly one DPU_OS target")
	}
	if !strings.EqualFold(request.TransferProtocol, "HTTP") {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate TransferProtocol must be HTTP")
	}
	if request.ImageURI == "" {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate ImageURI must be a non-empty string")
	}
	imageURI := request.ImageURI
	if !strings.Contains(imageURI, "://") {
		imageURI = "http://" + imageURI
	}
	parsed, err := url.Parse(imageURI)
	if err != nil {
		return dpfSelection{}, false, fmt.Errorf("parse DPU OS SimpleUpdate ImageURI: %w", err)
	}
	if parsed.Scheme != "http" || parsed.Host != dpfBFBRegistry || parsed.User != nil ||
		parsed.Fragment != "" || parsed.Path != "/bfb/" {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate ImageURI is outside the DPF BFB registry")
	}
	selection := parsed.RawQuery
	if !strings.HasPrefix(selection, "?") || !strings.HasSuffix(selection, "?/bfb-to-install") {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate ImageURI has an invalid combined BFB path")
	}
	selection = strings.TrimSuffix(strings.TrimPrefix(selection, "?"), "?/bfb-to-install")
	entries := strings.Split(selection, ",")
	if len(entries) != 2 {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate ImageURI must select one BFB and one bf.cfg")
	}
	if !strings.HasSuffix(entries[0], ".bfb") || strings.Contains(entries[0], "/") || !strings.HasPrefix(entries[1], "bfcfg/") {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate ImageURI has an invalid BFB selection")
	}
	for _, path := range entries {
		if !safeRelativePath(path) {
			return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate ImageURI contains an unsafe path")
		}
	}
	return dpfSelection{
		bfbURL:    "http://" + dpfBFBRegistry + "/bfb/" + entries[0],
		configURL: "http://" + dpfBFBRegistry + "/bfb/" + entries[1],
	}, true, nil
}

func safeRelativePath(path string) bool {
	for _, segment := range strings.Split(path, "/") {
		if segment == "" || segment == "." || segment == ".." {
			return false
		}
	}
	for _, character := range path {
		if character > 127 || !(character >= 'a' && character <= 'z' || character >= 'A' && character <= 'Z' || character >= '0' && character <= '9' || strings.ContainsRune("._-/", character)) {
			return false
		}
	}
	return true
}
