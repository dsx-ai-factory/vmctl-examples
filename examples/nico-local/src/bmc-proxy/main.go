// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT

// bmc-proxy supplies the Redfish firmware behavior that the virtual BMC cannot
// model itself. It otherwise forwards requests to the BMC unchanged.
package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/NVIDIA/vmctl/internal/installermedia"
)

const (
	ndfPath               = "/redfish/v1/Chassis/Card1/NetworkAdapters/NvidiaNetworkAdapter/NetworkDeviceFunctions/eth0f0"
	systemPath            = "/redfish/v1/Systems/Bluefield"
	simpleUpdatePath      = "/redfish/v1/UpdateService/Actions/UpdateService.SimpleUpdate"
	configMediaInsertPath = systemPath + "/VirtualMedia/ConfigCd/Actions/VirtualMedia.InsertMedia"
	configMediaPath       = systemPath + "/VirtualMedia/ConfigCd"
	mediaBootPath         = configMediaPath + "/Actions/Oem/VM.BootOnce"
	installTaskPath       = "/redfish/v1/TaskService/Tasks/nico-dpf-install"
	dpfOSTarget           = "redfish/v1/UpdateService/FirmwareInventory/DPU_OS"
	dpfBFBRegistry        = "192.168.50.250:30085"
	maxSimpleUpdateBytes  = 64 * 1024
	maxBFCfgBytes         = 128 * 1024
	provisioningPath      = "/provisioning/"
	dpfConfigHeader       = `cat << \EOF > /mnt/etc/cloud/cloud.cfg.d/dpf.cfg`
	dpfUserdataHeader     = `cat << \EOF > /mnt/var/lib/cloud/seed/nocloud-net/user-data`
)

var responseHeaders = []string{
	"Accept-Ranges", "Allow", "Cache-Control", "Content-Encoding",
	"Content-Range", "Content-Type", "Docker-Content-Digest",
	"Docker-Distribution-Api-Version", "ETag", "Last-Modified", "Link",
	"Location", "Retry-After", "X-Auth-Token",
}

type instance struct {
	listenAddress   string
	mediaAddress    string
	statusInterface string
	pfMAC           string
	dpuMAC          string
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
		mediaAddress:  "127.0.0.1:18543",
		pfMAC:         fmt.Sprintf("02:00:00:%02x:00:02", number),
		dpuMAC:        fmt.Sprintf("02:00:00:%02x:00:03", number),
	}, nil
}

type statusResolver func(string, string) (string, error)

type proxy struct {
	registry     *http.Client
	bf4Media     *bf4Transfer
	security     *certificateStore
	accountsPath string
	instance     instance
	client       *http.Client
	resolve      statusResolver
	media        *mediaStore
	rshim        *rshimInstaller
	installMu    sync.Mutex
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
	if len(args) != 4 {
		return errors.New("usage: bmc-proxy INSTANCE INTERFACE CERT KEY")
	}
	selected, err := instanceFor(args[0])
	if err != nil {
		return err
	}
	selected.statusInterface = args[1]
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil // Lab endpoints are reached directly, including scoped IPv6.
	transport.TLSClientConfig = &tls.Config{
		MinVersion:         tls.VersionTLS12,
		InsecureSkipVerify: true, // #nosec G402 -- The isolated example BMC uses a self-signed certificate; upstreamURL selects the local backend.
	}
	handler := &proxy{
		instance: selected,
		client:   &http.Client{Transport: transport, Timeout: 120 * time.Second},
		resolve:  statusAddress,
		media:    &mediaStore{root: filepath.Join("/var/lib/nico-local/dpf-media", args[0]), template: "/usr/share/nico-local/boot-artifacts/dpu-installer-template.img"},
	}
	handler.accountsPath = "/var/lib/vm-bmc-mock/accounts.json"
	handler.security, err = newCertificateStore(filepath.Dir(args[2]), args[2], args[3])
	if err != nil {
		return err
	}
	handler.registry = &http.Client{
		Transport:     handler.security.registryTransport(dpfBFBRegistry),
		Timeout:       120 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	if os.Getenv("NICO_LOCAL_BF4_PSID") != "" {
		handler.bf4Media = &bf4Transfer{directory: filepath.Join(filepath.Dir(args[2]), "bf4-media")}
	}
	if _, err := handler.media.accepted(); err != nil {
		return err
	}
	if mode := os.Getenv("NICO_LOCAL_BFB_MODE"); mode != "" {
		if mode != "stock-rshim" {
			return fmt.Errorf("unsupported NICO_LOCAL_BFB_MODE %q", mode)
		}
		pin, err := os.ReadFile("/usr/share/nico-local/rshim/stock-bfb.json")
		if err != nil {
			return fmt.Errorf("read stock BFB pin: %w", err)
		}
		handler.rshim, err = newRshimInstaller(filepath.Join("/var/lib/nico-local/rshim", args[0]), pin, handler.registry)
		if err != nil {
			return err
		}
		defer handler.rshim.close()
	}
	redfishServer := &http.Server{
		Addr:              selected.listenAddress,
		Handler:           handler,
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       130 * time.Second,
		WriteTimeout:      130 * time.Second,
		IdleTimeout:       30 * time.Second,
		TLSConfig:         &tls.Config{MinVersion: tls.VersionTLS12, GetConfigForClient: handler.security.tlsConfig},
	}
	mediaServer := &http.Server{
		Addr:              selected.mediaAddress,
		Handler:           handler.media,
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      30 * time.Second,
		IdleTimeout:       30 * time.Second,
	}
	redfishListener, err := net.Listen("tcp", selected.listenAddress)
	if err != nil {
		return fmt.Errorf("listen for Redfish compatibility requests: %w", err)
	}
	mediaListener, err := net.Listen("tcp", selected.mediaAddress)
	if err != nil {
		if closeErr := redfishListener.Close(); closeErr != nil {
			err = errors.Join(err, fmt.Errorf("close Redfish listener: %w", closeErr))
		}
		return fmt.Errorf("listen for DPF provisioning media requests: %w", err)
	}
	failures := make(chan error, 2)
	go func() {
		failures <- normalizeServeError("serve Redfish compatibility endpoint", redfishServer.ServeTLS(redfishListener, args[2], args[3]))
	}()
	go func() {
		failures <- normalizeServeError("serve DPF provisioning media", mediaServer.Serve(mediaListener))
	}()
	serveErr := <-failures
	closeErr := errors.Join(redfishServer.Close(), mediaServer.Close())
	otherErr := <-failures
	return errors.Join(serveErr, otherErr, closeErr)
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

// DPF enrolls its CA through Redfish after the proxy starts. Read the
// current truststore on each new connection, including after CA rotation.
func (s *certificateStore) registryTransport(registry string) *http.Transport {
	// Each download must authenticate against the current CA set, even if
	// the previous transfer finished just before a CA was removed.
	return &http.Transport{
		DisableKeepAlives: true,
		DialTLSContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			if addr != registry {
				return nil, fmt.Errorf("unexpected registry address %q", addr)
			}
			roots := x509.NewCertPool()
			s.mu.RLock()
			for _, cert := range s.state.CAs {
				roots.AppendCertsFromPEM([]byte(cert))
			}
			s.mu.RUnlock()
			dialer := tls.Dialer{Config: &tls.Config{MinVersion: tls.VersionTLS12, RootCAs: roots}}
			return dialer.DialContext(ctx, network, addr)
		},
	}
}

// Read the mock's active credential after authenticating the client certificate.
func (p *proxy) administratorPassword(user string) (string, error) {
	data, err := os.ReadFile(p.accountsPath)
	if err != nil {
		return "", err
	}
	var db struct {
		Accounts []struct {
			Username string
			Password string
			RoleID   string `json:"role_id"`
		}
	}
	if err := json.Unmarshal(data, &db); err != nil {
		return "", errors.New("invalid BMC accounts database")
	}
	for _, account := range db.Accounts {
		if account.Username == user && account.RoleID == "Administrator" {
			return account.Password, nil
		}
	}
	return "", nil
}

func (p *proxy) serveHTTP(response http.ResponseWriter, request *http.Request) error {
	if p.security != nil {
		if request.TLS != nil && len(request.TLS.PeerCertificates) > 0 {
			user, err := p.security.administratorIdentity(request.TLS)
			if err != nil {
				log.Printf("bmc-proxy: rejected client identity: %v", err)
				writeJSONError(response, http.StatusUnauthorized, "BMC administrator authentication required")
				return nil
			}
			request = request.Clone(request.Context())
			request.Header.Del("X-Auth-Token")
			password, err := p.administratorPassword(user)
			if err != nil {
				return err
			}
			if password == "" {
				writeJSONError(response, http.StatusUnauthorized, "BMC administrator account unavailable")
				return nil
			}
			request.SetBasicAuth(user, password)
		}
		if handled, err := p.serveCertificates(response, request); handled || err != nil {
			return err
		}
	}
	requestPath := request.URL.Path
	if request.Method == http.MethodGet && requestPath == installTaskPath {
		status, err := p.installStatus(request.Context())
		if err != nil {
			return err
		}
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
	if handled, err := p.serveBF4Transfer(response, request, requestBody); handled || err != nil {
		return err
	}
	if os.Getenv("NICO_LOCAL_BF4_PSID") != "" && request.Method == http.MethodPatch &&
		requestPath == "/redfish/v1/Chassis/BlueField_0/NetworkAdapters/BlueField_NIC_0/Oem/Nvidia/HostPrivilegeConfig/Settings" {
		ok, err := p.certificateAdministrator(request)
		if err != nil {
			return err
		}
		if !ok {
			writeJSONError(response, http.StatusUnauthorized, "administrator certificate required")
			return nil
		}
		var settings map[string]string
		if json.Unmarshal(requestBody, &settings) != nil || len(settings) != 1 || settings["PrivilegeMode"] != "Restricted" {
			writeJSONError(response, http.StatusBadRequest, "expected Restricted privilege mode")
			return nil
		}
		cmd := exec.CommandContext(request.Context(), "/usr/local/libexec/vm-bmc-virsh", "require-host-privilege", "power-target", "Restricted")
		if output, err := cmd.CombinedOutput(); err != nil {
			return fmt.Errorf("verify restricted BF4 board policy: %w: %s", err, output)
		}
		return writeJSON(response, http.StatusOK, settings)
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
			https := strings.HasPrefix(selection.bfbURL, "https://")
			if p.rshim != nil && !https {
				writeJSONError(response, http.StatusBadRequest, "RShim requires HTTPS for firmware and configuration")
				return nil
			}
			if p.rshim == nil && https {
				writeJSONError(response, http.StatusBadRequest, "HTTPS requires RShim, legacy installer media supports only HTTP")
				return nil
			}
			p.installMu.Lock()
			defer p.installMu.Unlock()
			if p.rshim != nil {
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
			mediaURL, err := p.prepareProvisioningMedia(request.Context(), selection)
			if err != nil {
				return err
			}
			if err := p.insertConfigMedia(request.Context(), upstream, request.Header, mediaURL); err != nil {
				return err
			}
			if err := p.selectDPUInstaller(request.Context(), upstream, request.Header, mediaURL); err != nil {
				return err
			}
			selected, found, err := installermedia.ReadRequest(filepath.Join(p.media.root, filepath.Base(mediaURL)))
			if err != nil {
				return err
			}
			if !found {
				return errors.New("accepted installer medium has no request identity")
			}
			if err := p.media.markAccepted(selected.ID); err != nil {
				return err
			}
			response.Header().Set("Location", installTaskPath)
			return writeJSON(response, http.StatusAccepted, installTask(installermedia.Status{RequestID: selected.ID, Phase: "waiting"}))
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
	if request.Method == http.MethodGet && requestPath == "/redfish/v1/Managers/Bluefield_BMC/Oem/Nvidia" && upstreamResponse.StatusCode == http.StatusMethodNotAllowed && p.rshim != nil && request.TLS != nil && len(request.TLS.VerifiedChains) > 0 {
		_, statErr := os.Stat("/dev/rshim0/boot")
		return writeJSON(response, http.StatusOK, map[string]any{"BmcRShim": map[string]bool{"BmcRShimEnabled": statErr == nil}})
	}
	// DPF reads the BF4 NIC PSID from the Redfish computer system's AssetTag.
	if psid := os.Getenv("NICO_LOCAL_BF4_PSID"); psid != "" && request.Method == http.MethodGet &&
		strings.HasPrefix(requestPath, "/redfish/v1/Systems/") && upstreamResponse.StatusCode == http.StatusOK {
		var inventory map[string]any
		if err := json.Unmarshal(body, &inventory); err == nil && inventory["Model"] == "BlueField-4" && inventory["@odata.id"] == requestPath {
			inventory["AssetTag"] = psid
			body, err = json.Marshal(inventory)
			if err != nil {
				return fmt.Errorf("encode BF4 inventory: %w", err)
			}
		}
	}
	if p.bf4Media == nil && request.Method == http.MethodGet && requestPath == systemPath && upstreamResponse.StatusCode == http.StatusOK {
		var system map[string]any
		if err := json.Unmarshal(body, &system); err != nil {
			return fmt.Errorf("decode virtual BMC system inventory: %w", err)
		}
		status, err := p.installStatus(request.Context())
		if err != nil {
			return err
		}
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

func (p *proxy) prepareProvisioningMedia(ctx context.Context, selection dpfSelection) (string, error) {
	config, err := p.fetchProvisioningConfig(ctx, selection)
	if err != nil {
		return "", err
	}
	path, err := p.media.prepare(selection, config)
	if err != nil {
		return "", err
	}
	return "http://" + p.instance.mediaAddress + path, nil
}

func (p *proxy) fetchProvisioningConfig(ctx context.Context, selection dpfSelection) ([]byte, error) {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, selection.configURL, nil)
	if err != nil {
		return nil, fmt.Errorf("create bf.cfg request: %w", err)
	}
	client := p.registry
	if client == nil {
		client = p.client
	}
	response, err := client.Do(request)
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
	limit := maxBFCfgBytes
	if p.rshim != nil {
		limit = maxRshimConfigBytes
	}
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

func (p *proxy) insertConfigMedia(ctx context.Context, upstream *url.URL, headers http.Header, configURL string) error {
	body, err := json.Marshal(map[string]any{
		"Image": configURL, "Inserted": true, "WriteProtected": true,
	})
	if err != nil {
		return fmt.Errorf("encode ConfigCd request: %w", err)
	}
	mediaURL := *upstream
	mediaURL.Path = configMediaInsertPath
	mediaURL.RawQuery = ""
	response, err := p.do(ctx, http.MethodPost, &mediaURL, headers, body)
	if err != nil {
		return fmt.Errorf("insert DPF configuration media: %w", err)
	}
	defer func() {
		if closeErr := response.Body.Close(); closeErr != nil {
			log.Printf("bmc-proxy: close ConfigCd response: %v", closeErr)
		}
	}()
	if _, err := io.Copy(io.Discard, response.Body); err != nil {
		return fmt.Errorf("read ConfigCd response: %w", err)
	}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return fmt.Errorf("insert DPF configuration media: virtual BMC returned %s", response.Status)
	}
	return nil
}

// The OEM action binds the exact image URL and inserted ID, selects that medium,
// and starts/resets the target without reapplying legacy disk/network overrides.
func (p *proxy) selectDPUInstaller(ctx context.Context, upstream *url.URL, headers http.Header, imageURL string) error {
	var media struct {
		Image          string
		Inserted       bool
		WriteProtected bool
		Oem            struct{ VM struct{ MediaId string } }
	}
	if err := p.mediaCall(ctx, upstream, headers, http.MethodGet, configMediaPath, nil, &media); err != nil {
		return err
	}
	if !media.Inserted || !media.WriteProtected || media.Image != imageURL || media.Oem.VM.MediaId == "" {
		return errors.New("virtual BMC did not acknowledge the exact inserted read-only installer medium")
	}
	var accepted struct {
		Image   string
		MediaId string
	}
	if err := p.mediaCall(ctx, upstream, headers, http.MethodPost, mediaBootPath,
		map[string]string{"Image": imageURL, "MediaId": media.Oem.VM.MediaId}, &accepted); err != nil {
		return err
	}
	if accepted.Image != imageURL || accepted.MediaId != media.Oem.VM.MediaId {
		return errors.New("virtual BMC did not acknowledge the exact media boot identity")
	}
	return nil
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
	scheme := "http"
	if strings.EqualFold(request.TransferProtocol, "HTTPS") {
		scheme = "https"
	} else if !strings.EqualFold(request.TransferProtocol, "HTTP") {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate TransferProtocol must be HTTP or HTTPS")
	}
	if request.ImageURI == "" {
		return dpfSelection{}, false, errors.New("DPU OS SimpleUpdate ImageURI must be a non-empty string")
	}
	imageURI := request.ImageURI
	if !strings.Contains(imageURI, "://") {
		imageURI = scheme + "://" + imageURI
	}
	parsed, err := url.Parse(imageURI)
	if err != nil {
		return dpfSelection{}, false, fmt.Errorf("parse DPU OS SimpleUpdate ImageURI: %w", err)
	}
	if parsed.Scheme != scheme || parsed.Host != dpfBFBRegistry || parsed.User != nil ||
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
		bfbURL:    scheme + "://" + dpfBFBRegistry + "/bfb/" + entries[0],
		configURL: scheme + "://" + dpfBFBRegistry + "/bfb/" + entries[1],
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

// statusAddress uses the DPU's explicitly configured EUI-64 link-local address.
// It needs neither a DHCP lease lookup nor a populated control-plane ARP table.
func statusAddress(targetMAC, networkInterface string) (string, error) {
	mac, err := net.ParseMAC(targetMAC)
	if err != nil {
		return "", fmt.Errorf("parse DPU status MAC: %w", err)
	}
	if len(mac) != 6 || networkInterface == "" {
		return "", errors.New("DPU status requires a six-byte MAC and network interface")
	}
	address := net.IP{0xfe, 0x80, 0, 0, 0, 0, 0, 0, mac[0] ^ 2, mac[1], mac[2], 0xff, 0xfe, mac[3], mac[4], mac[5]}
	return address.String() + "%" + networkInterface, nil
}
