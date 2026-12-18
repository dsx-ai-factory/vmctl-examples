// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"io"
	"math/big"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type testCA struct {
	certificate *x509.Certificate
	key         *ecdsa.PrivateKey
	pem         string
}

func makeTestCA(t *testing.T) testCA {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "fixture CA"}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign | x509.KeyUsageDigitalSignature}
	der, err := x509.CreateCertificate(rand.Reader, tpl, tpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	cert, err := x509.ParseCertificate(der)
	if err != nil {
		t.Fatal(err)
	}
	return testCA{cert, key, string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}))}
}
func (ca testCA) sign(t *testing.T, csrPEM string) string {
	t.Helper()
	block, _ := pem.Decode([]byte(csrPEM))
	if block == nil {
		t.Fatal("missing CSR")
	}
	csr, err := x509.ParseCertificateRequest(block.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	if err = csr.CheckSignature(); err != nil {
		t.Fatal(err)
	}
	tpl := &x509.Certificate{SerialNumber: big.NewInt(time.Now().UnixNano()), Subject: csr.Subject, IPAddresses: csr.IPAddresses, DNSNames: csr.DNSNames, NotBefore: time.Now().Add(-time.Minute), NotAfter: time.Now().Add(30 * time.Minute), ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth, x509.ExtKeyUsageClientAuth}, KeyUsage: x509.KeyUsageDigitalSignature}
	der, err := x509.CreateCertificate(rand.Reader, tpl, ca.certificate, csr.PublicKey, ca.key)
	if err != nil {
		t.Fatal(err)
	}
	return string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}))
}
func testCertificateStore(t *testing.T) (*certificateStore, string, string) {
	t.Helper()
	root := t.TempDir()
	ca := makeTestCA(t)
	certPath, keyPath := filepath.Join(root, "bootstrap.crt"), filepath.Join(root, "bootstrap.key")
	keyDER, err := x509.MarshalPKCS8PrivateKey(ca.key)
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(certPath, []byte(ca.pem), 0600); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(keyPath, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER}), 0600); err != nil {
		t.Fatal(err)
	}
	store, err := newCertificateStore(root, certPath, keyPath)
	if err != nil {
		t.Fatal(err)
	}
	return store, certPath, keyPath
}
func csrFor(address string) csrParameters {
	p := csrParameters{CommonName: address, Country: "US", Organization: "fixture", AlternativeNames: []string{"IP: " + address, "DNS: localhost"}}
	p.CertificateCollection.ODataID = "/redfish/v1/Managers/BMC/NetworkProtocol/HTTPS/Certificates"
	return p
}
func TestBMCCertificateLifecycleSurvivesRestart(t *testing.T) {
	store, certPath, keyPath := testCertificateStore(t)
	ca := makeTestCA(t)
	id, err := store.installCA(ca.pem)
	if err != nil {
		t.Fatal(err)
	}
	duplicate, err := store.installCA(ca.pem)
	if err != nil || duplicate != id {
		t.Fatal("CA install is not idempotent")
	}
	csr, err := store.generateCSR(csrFor("127.0.0.1"))
	if err != nil {
		t.Fatal(err)
	}
	// The CSR's pending key must survive restart before the CA answers it.
	store, err = newCertificateStore(store.root, certPath, keyPath)
	if err != nil {
		t.Fatal(err)
	}
	issued := ca.sign(t, csr)
	if err = store.replaceServer(issued); err != nil {
		t.Fatal(err)
	}
	if err = store.replaceServer(issued); err != nil {
		t.Fatal("repeat certificate installation must be idempotent")
	}
	next := store.copyState()
	next.Enabled = true
	if err = store.saveState(next); err != nil {
		t.Fatal(err)
	}
	store, err = newCertificateStore(store.root, certPath, keyPath)
	if err != nil {
		t.Fatal(err)
	}
	config, err := store.tlsConfig(nil)
	if err != nil {
		t.Fatal(err)
	}
	if config.ClientAuth != tls.VerifyClientCertIfGiven || len(config.ClientCAs.Subjects()) != 1 {
		t.Fatal("CA policy was not restored")
	}
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(204) }))
	server.TLS = config
	server.StartTLS()
	defer server.Close()
	roots := x509.NewCertPool()
	roots.AddCert(ca.certificate)
	client := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12}}}
	defer client.CloseIdleConnections()
	response, err := client.Get(server.URL)
	if err != nil {
		t.Fatal("served certificate did not verify:", err)
	}
	response.Body.Close()
	info, err := os.Stat(filepath.Join(store.root, "active-certificate.pem"))
	if err != nil || info.Mode().Perm() != 0600 {
		t.Fatal("active private key bundle permissions")
	}
	if _, err = os.Stat(filepath.Join(store.root, "pending-csr.pem")); !os.IsNotExist(err) {
		t.Fatal("obsolete CSR key remains")
	}
	if !strings.Contains(store.certificatePEM, "CERTIFICATE") || strings.Contains(store.certificatePEM, "PRIVATE KEY") {
		t.Fatal("public certificate response includes a key")
	}
}
func TestBMCCertificateRejectsWrongKeyAndIssuer(t *testing.T) {
	store, _, _ := testCertificateStore(t)
	ca := makeTestCA(t)
	otherCA := makeTestCA(t)
	if _, err := store.installCA(ca.pem); err != nil {
		t.Fatal(err)
	}
	csr, err := store.generateCSR(csrFor("127.0.0.1"))
	if err != nil {
		t.Fatal(err)
	}
	if err = store.replaceServer(otherCA.sign(t, csr)); err == nil {
		t.Fatal("accepted an untrusted issuer")
	}
	other, _, _ := testCertificateStore(t)
	otherCSR, err := other.generateCSR(csrFor("127.0.0.1"))
	if err != nil {
		t.Fatal(err)
	}
	if err = store.replaceServer(ca.sign(t, otherCSR)); err == nil {
		t.Fatal("accepted another BMC's certificate")
	}
	if err = store.replaceServer(ca.sign(t, csr)); err != nil {
		t.Fatal(err)
	}
}
func TestBMCCertificateTruststoreFailureDoesNotChangePolicy(t *testing.T) {
	store, _, _ := testCertificateStore(t)
	ca := makeTestCA(t)
	badRoot := filepath.Join(t.TempDir(), "not-a-directory")
	if err := os.WriteFile(badRoot, []byte("file"), 0600); err != nil {
		t.Fatal(err)
	}
	store.root = badRoot
	if _, err := store.installCA(ca.pem); err == nil {
		t.Fatal("accepted failed persistence")
	}
	if len(store.state.CAs) != 0 || store.state.NextID != 1 {
		t.Fatal("failed persistence changed trust policy")
	}
	if _, err := store.generateCSR(csrFor("127.0.0.1")); err == nil {
		t.Fatal("accepted failed CSR persistence")
	}
	if store.pending != nil {
		t.Fatal("failed persistence replaced the pending key")
	}
}
func certificateTestProxy(t *testing.T) *proxy {
	t.Helper()
	store, _, _ := testCertificateStore(t)
	return &proxy{security: store, client: &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		status, body := 200, `{}`
		headers := http.Header{}
		switch request.Method + " " + request.URL.Path {
		case "POST /redfish/v1/SessionService/Sessions":
			var input map[string]string
			json.NewDecoder(request.Body).Decode(&input)
			if input["UserName"] != "root" || input["Password"] != "fixture-password" {
				status = 401
				break
			}
			status = 201
			headers.Set("X-Auth-Token", "fixture-token")
			headers.Set("Location", "/redfish/v1/SessionService/Sessions/fixture")
		case "DELETE /redfish/v1/SessionService/Sessions/fixture":
			if request.Header.Get("X-Auth-Token") != "fixture-token" {
				status = 401
			} else {
				status = 204
			}
		case "GET /redfish/v1/Managers/BMC":
		default:
			status = 404
		}
		return &http.Response{StatusCode: status, Header: headers, Body: io.NopCloser(strings.NewReader(body))}, nil
	})}}
}
func certificateRequest(t *testing.T, p *proxy, method, path string, body any, authenticated bool) *httptest.ResponseRecorder {
	t.Helper()
	var data []byte
	if body != nil {
		var err error
		data, err = json.Marshal(body)
		if err != nil {
			t.Fatal(err)
		}
	}
	request := httptest.NewRequest(method, path, bytes.NewReader(data))
	if authenticated {
		request.SetBasicAuth("root", "fixture-password")
	}
	response := httptest.NewRecorder()
	p.ServeHTTP(response, request)
	return response
}
func TestBMCCertificateAPIAuthenticationAndPublicResponses(t *testing.T) {
	p := certificateTestProxy(t)
	ca := makeTestCA(t)
	trust := "/redfish/v1/Managers/BMC/Truststore/Certificates"
	body := map[string]string{"CertificateString": ca.pem, "CertificateType": "PEM"}
	if response := certificateRequest(t, p, "POST", trust, body, false); response.Code != 401 {
		t.Fatal("unauthenticated certificate administration was accepted")
	}
	wrong := httptest.NewRequest("POST", trust, strings.NewReader(`{}`))
	wrong.SetBasicAuth("root", "wrong-password")
	out := httptest.NewRecorder()
	p.ServeHTTP(out, wrong)
	if out.Code != 401 {
		t.Fatal("invalid BMC credentials were accepted")
	}
	response := certificateRequest(t, p, "POST", trust, body, true)
	if response.Code != 200 {
		t.Fatal(response.Code, response.Body.String())
	}
	location := response.Header().Get("Location")
	response = certificateRequest(t, p, "GET", location, nil, true)
	if response.Code != 200 || strings.Contains(response.Body.String(), "PRIVATE KEY") {
		t.Fatal("CA readback failed")
	}
	response = certificateRequest(t, p, "POST", generateCSRPath, csrFor("127.0.0.1"), true)
	if response.Code != 200 {
		t.Fatal(response.Code, response.Body.String())
	}
	var generated map[string]string
	if err := json.Unmarshal(response.Body.Bytes(), &generated); err != nil {
		t.Fatal(err)
	}
	issued := ca.sign(t, generated["CSRString"])
	response = certificateRequest(t, p, "POST", replaceCertificatePath, map[string]any{"CertificateString": issued, "CertificateType": "PEM", "CertificateUri": map[string]string{"@odata.id": "/redfish/v1/Managers/BMC/NetworkProtocol/HTTPS/Certificates/1"}}, true)
	if response.Code != 200 {
		t.Fatal(response.Code, response.Body.String())
	}
	response = certificateRequest(t, p, "GET", "/redfish/v1/Managers/BMC/NetworkProtocol/HTTPS/Certificates/1", nil, true)
	if response.Code != 200 || strings.Contains(response.Body.String(), "PRIVATE KEY") {
		t.Fatal("server certificate readback failed")
	}
	response = certificateRequest(t, p, "PATCH", "/redfish/v1/AccountService", map[string]any{"Oem": map[string]any{"OpenBMC": map[string]any{"AuthMethods": map[string]bool{"TLS": true}}}}, true)
	if response.Code != 200 || !p.security.state.Enabled {
		t.Fatal("mTLS policy did not persist")
	}
	response = certificateRequest(t, p, "DELETE", location, nil, true)
	if response.Code != 204 || len(p.security.state.CAs) != 0 {
		t.Fatal("CA removal failed")
	}
}
func TestBMCTLSVerifiesPresentedClientCertificate(t *testing.T) {
	store, _, _ := testCertificateStore(t)
	ca := makeTestCA(t)
	if _, err := store.installCA(ca.pem); err != nil {
		t.Fatal(err)
	}
	csr, err := store.generateCSR(csrFor("127.0.0.1"))
	if err != nil {
		t.Fatal(err)
	}
	if err = store.replaceServer(ca.sign(t, csr)); err != nil {
		t.Fatal(err)
	}
	next := store.copyState()
	next.Enabled = true
	if err = store.saveState(next); err != nil {
		t.Fatal(err)
	}
	config, _ := store.tlsConfig(nil)
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if len(r.TLS.VerifiedChains) == 0 {
			w.WriteHeader(401)
			return
		}
		w.WriteHeader(204)
	}))
	server.TLS = config
	server.StartTLS()
	defer server.Close()
	roots := x509.NewCertPool()
	roots.AddCert(ca.certificate)
	for _, trusted := range []bool{true, false} {
		signer := ca
		if !trusted {
			signer = makeTestCA(t)
		}
		key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
		if err != nil {
			t.Fatal(err)
		}
		csrDER, err := x509.CreateCertificateRequest(rand.Reader, &x509.CertificateRequest{Subject: pkix.Name{CommonName: "root"}}, key)
		if err != nil {
			t.Fatal(err)
		}
		certPEM := signer.sign(t, string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE REQUEST", Bytes: csrDER})))
		keyDER, _ := x509.MarshalPKCS8PrivateKey(key)
		clientCert, err := tls.X509KeyPair([]byte(certPEM), pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER}))
		if err != nil {
			t.Fatal(err)
		}
		client := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS12, RootCAs: roots, GetClientCertificate: func(*tls.CertificateRequestInfo) (*tls.Certificate, error) { return &clientCert, nil }}}}
		response, err := client.Get(server.URL)
		if trusted {
			if err != nil {
				t.Fatal(err)
			}
			if response.StatusCode != 204 {
				t.Fatal("trusted client not authenticated")
			}
			response.Body.Close()
		} else {
			if err == nil {
				response.Body.Close()
				t.Fatal("untrusted client certificate accepted")
			}
		}
		client.CloseIdleConnections()
	}
}
func TestBMCCSRRejectsMalformedSAN(t *testing.T) {
	store, _, _ := testCertificateStore(t)
	p := csrFor("127.0.0.1")
	p.AlternativeNames = []string{"IP: not-an-address"}
	if _, err := store.generateCSR(p); err == nil {
		t.Fatal("accepted malformed IP SAN")
	}
	if _, err := store.installCA("not a certificate"); err == nil {
		t.Fatal("accepted invalid CA")
	}
}

func TestBMCCertificateReplacementReloadsLiveListener(t *testing.T) {
	store, _, _ := testCertificateStore(t)
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(204) }))
	server.TLS = &tls.Config{MinVersion: tls.VersionTLS12, GetConfigForClient: store.tlsConfig}
	server.StartTLS()
	defer server.Close()
	ca := makeTestCA(t)
	roots := x509.NewCertPool()
	roots.AddCert(ca.certificate)
	client := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS12, RootCAs: roots}}}
	defer client.CloseIdleConnections()
	if response, err := client.Get(server.URL); err == nil {
		response.Body.Close()
		t.Fatal("bootstrap certificate unexpectedly trusted")
	}
	if _, err := store.installCA(ca.pem); err != nil {
		t.Fatal(err)
	}
	csr, err := store.generateCSR(csrFor("127.0.0.1"))
	if err != nil {
		t.Fatal(err)
	}
	if err = store.replaceServer(ca.sign(t, csr)); err != nil {
		t.Fatal(err)
	}
	response, err := client.Get(server.URL)
	if err != nil {
		t.Fatal("running listener did not reload certificate:", err)
	}
	response.Body.Close()
	if response.StatusCode != 204 {
		t.Fatal(response.StatusCode)
	}
}

func TestBMCServerCertificateInputCannotPublishKeys(t *testing.T) {
	store, _, _ := testCertificateStore(t)
	ca := makeTestCA(t)
	if _, err := store.installCA(ca.pem); err != nil {
		t.Fatal(err)
	}
	csr, err := store.generateCSR(csrFor("127.0.0.1"))
	if err != nil {
		t.Fatal(err)
	}
	issued := ca.sign(t, csr)
	keyDER, err := x509.MarshalPKCS8PrivateKey(ca.key)
	if err != nil {
		t.Fatal(err)
	}
	mixed := issued + string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER}))
	if err = store.replaceServer(mixed); err == nil {
		t.Fatal("accepted private key data in a public certificate resource")
	}
	if err = store.replaceServer(issued); err != nil {
		t.Fatal(err)
	}
}

func TestMTLSIdentityReachesAuthenticatedBackend(t *testing.T) {
	for _, scenario := range []string{"admin", "root", "unknown", "unverified", "revoked", "disabled", "missing-password", "anonymous"} {
		t.Run(scenario, func(t *testing.T) {
			store, _, _ := testCertificateStore(t)
			ca := makeTestCA(t)
			if _, err := store.installCA(ca.pem); err != nil {
				t.Fatal(err)
			}
			store.state.Enabled = true
			user := "admin"
			if scenario == "root" || scenario == "unknown" {
				user = scenario
			}
			key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
			if err != nil {
				t.Fatal(err)
			}
			template := &x509.Certificate{SerialNumber: big.NewInt(9), Subject: pkix.Name{CommonName: user}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}}
			der, err := x509.CreateCertificate(rand.Reader, template, ca.certificate, &key.PublicKey, ca.key)
			if err != nil {
				t.Fatal(err)
			}
			leaf, err := x509.ParseCertificate(der)
			if err != nil {
				t.Fatal(err)
			}
			connection := &tls.ConnectionState{PeerCertificates: []*x509.Certificate{leaf}, VerifiedChains: [][]*x509.Certificate{{leaf, ca.certificate}}}
			password := "fixture-backend-password"
			switch scenario {
			case "unverified":
				connection.VerifiedChains = nil
			case "revoked":
				store.state.CAs = map[string]string{}
			case "disabled":
				store.state.Enabled = false
			case "missing-password":
				password = ""
			case "anonymous":
				connection = nil
			}
			forwarded := 0
			accountsPath := filepath.Join(t.TempDir(), "accounts.json")
			data, err := json.Marshal(map[string]any{"accounts": []map[string]string{{"username": user, "role_id": "Administrator", "password": password}}})
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(accountsPath, data, 0600); err != nil {
				t.Fatal(err)
			}
			p := &proxy{security: store, accountsPath: accountsPath, client: &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
				forwarded++
				name, value, _ := request.BasicAuth()
				code := http.StatusUnauthorized
				if name == user && value == "fixture-backend-password" {
					code = http.StatusOK
				}
				if request.Header.Get("X-Auth-Token") != "" {
					t.Error("forwarded caller-supplied session token")
				}
				return &http.Response{StatusCode: code, Header: make(http.Header), Body: io.NopCloser(strings.NewReader(`{"Members":[]}`))}, nil
			})}}
			request := httptest.NewRequest(http.MethodGet, "/redfish/v1/Systems", nil)
			request.TLS = connection
			if scenario != "anonymous" {
				request.Header.Set("X-Auth-Token", "caller-supplied")
			}
			result := httptest.NewRecorder()
			p.ServeHTTP(result, request)
			want := http.StatusUnauthorized
			if scenario == "admin" || scenario == "root" {
				want = http.StatusOK
			}
			if result.Code != want {
				t.Fatalf("status %d, want %d", result.Code, want)
			}
			if want != http.StatusOK && scenario != "anonymous" && forwarded != 0 {
				t.Fatal("untrusted identity reached backend")
			}
			if _, _, ok := request.BasicAuth(); ok {
				t.Fatal("mutated caller request credentials")
			}
		})
	}
}

func TestAdministratorPasswordTracksMockRotationAndRole(t *testing.T) {
	p := &proxy{accountsPath: filepath.Join(t.TempDir(), "accounts.json")}
	for _, account := range []struct{ user, role, password, want string }{
		{"admin", "Administrator", "initial", "initial"},
		{"admin", "Administrator", "rotated", "rotated"},
		{"admin", "Operator", "rotated", ""},
		{"other", "Administrator", "other-password", ""},
	} {
		data, err := json.Marshal(map[string]any{"accounts": []map[string]string{{
			"username": account.user, "role_id": account.role, "password": account.password,
		}}})
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p.accountsPath, data, 0600); err != nil {
			t.Fatal(err)
		}
		got, err := p.administratorPassword("admin")
		if err != nil || got != account.want {
			t.Fatalf("credential lookup for %s/%s did not match the current account", account.user, account.role)
		}
	}
}
