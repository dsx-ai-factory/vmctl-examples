// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"crypto"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

const certificateService = "/redfish/v1/CertificateService"
const generateCSRPath = certificateService + "/Actions/CertificateService.GenerateCSR"
const replaceCertificatePath = certificateService + "/Actions/CertificateService.ReplaceCertificate"

// All private key material stays on the BMC guest. The active bundle is replaced
// atomically, so an interrupted certificate update cannot split a key/cert pair.
type certificateStore struct {
	mu             sync.RWMutex
	root           string
	active         tls.Certificate
	certificatePEM string
	pending        crypto.Signer
	csr            *x509.CertificateRequest
	state          certificateState
}

type certificateState struct {
	Version int               `json:"version"`
	NextID  int               `json:"nextID"`
	Enabled bool              `json:"enabled"`
	CAs     map[string]string `json:"cas"`
}

func newCertificateStore(root, certPath, keyPath string) (*certificateStore, error) {
	s := &certificateStore{root: root, state: certificateState{Version: 1, NextID: 1, CAs: map[string]string{}}}
	cert, err := tls.LoadX509KeyPair(certPath, keyPath)
	if err != nil {
		return nil, err
	}
	if data, err := os.ReadFile(filepath.Join(root, "active-certificate.pem")); err == nil {
		cert, err = tls.X509KeyPair(data, data)
		if err != nil {
			return nil, fmt.Errorf("invalid saved certificate bundle: %w", err)
		}
	} else if !os.IsNotExist(err) {
		return nil, err
	}
	s.active = cert
	s.certificatePEM = publicChain(cert.Certificate)
	if data, err := os.ReadFile(filepath.Join(root, "certificate-state.json")); err == nil {
		if err = json.Unmarshal(data, &s.state); err != nil {
			return nil, err
		}
		if s.state.Version != 1 || s.state.NextID < 1 || s.state.CAs == nil || len(s.state.CAs) > 10 {
			return nil, errors.New("invalid BMC certificate state")
		}
		for id, text := range s.state.CAs {
			ca, err := parseCACertificate(text)
			if err != nil {
				return nil, err
			}
			s.state.CAs[id] = publicChain([][]byte{ca.Raw})
		}
	} else if !os.IsNotExist(err) {
		return nil, err
	}
	if data, err := os.ReadFile(filepath.Join(root, "pending-csr.pem")); err == nil {
		keyBlock, rest := pem.Decode(data)
		csrBlock, _ := pem.Decode(rest)
		if keyBlock == nil || csrBlock == nil || keyBlock.Type != "PRIVATE KEY" || csrBlock.Type != "CERTIFICATE REQUEST" {
			return nil, errors.New("invalid saved BMC CSR")
		}
		key, err := x509.ParsePKCS8PrivateKey(keyBlock.Bytes)
		if err != nil {
			return nil, err
		}
		signer, ok := key.(crypto.Signer)
		if !ok {
			return nil, errors.New("unsupported saved CSR key")
		}
		csr, err := x509.ParseCertificateRequest(csrBlock.Bytes)
		if err != nil {
			return nil, err
		}
		if err = csr.CheckSignature(); err != nil {
			return nil, err
		}
		want, _ := x509.MarshalPKIXPublicKey(signer.Public())
		got, _ := x509.MarshalPKIXPublicKey(csr.PublicKey)
		if !bytes.Equal(want, got) {
			return nil, errors.New("saved CSR/key mismatch")
		}
		active, err := x509.ParseCertificate(cert.Certificate[0])
		if err != nil {
			return nil, err
		}
		if bytes.Equal(active.RawSubjectPublicKeyInfo, want) {
			s.cleanupCSR()
		} else {
			s.pending, s.csr = signer, csr
		}
	} else if !os.IsNotExist(err) {
		return nil, err
	}
	return s, nil
}

func atomicCertificateFile(path string, data []byte) error {
	file, err := os.CreateTemp(filepath.Dir(path), ".certificate-*")
	if err != nil {
		return err
	}
	name := file.Name()
	defer os.Remove(name)
	if err = file.Chmod(0600); err == nil {
		_, err = file.Write(data)
	}
	if err == nil {
		err = file.Sync()
	}
	closeErr := file.Close()
	if err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	return os.Rename(name, path)
}

func (s *certificateStore) saveState(next certificateState) error {
	data, err := json.Marshal(next)
	if err != nil {
		return err
	}
	if err = atomicCertificateFile(filepath.Join(s.root, "certificate-state.json"), data); err != nil {
		return err
	}
	s.state = next
	return nil
}

func (s *certificateStore) copyState() certificateState {
	next := s.state
	next.CAs = make(map[string]string, len(s.state.CAs))
	for id, cert := range s.state.CAs {
		next.CAs[id] = cert
	}
	return next
}

func parseCACertificate(text string) (*x509.Certificate, error) {
	block, rest := pem.Decode([]byte(text))
	if block == nil || block.Type != "CERTIFICATE" || len(bytes.TrimSpace(rest)) != 0 {
		return nil, errors.New("one PEM CA certificate is required")
	}
	cert, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		return nil, err
	}
	if !cert.IsCA || !cert.BasicConstraintsValid || cert.KeyUsage&x509.KeyUsageCertSign == 0 {
		return nil, errors.New("certificate cannot sign certificates")
	}
	return cert, nil
}

func (s *certificateStore) tlsConfig(*tls.ClientHelloInfo) (*tls.Config, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	config := &tls.Config{MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{s.active}}
	if s.state.Enabled {
		pool := x509.NewCertPool()
		for _, text := range s.state.CAs {
			pool.AppendCertsFromPEM([]byte(text))
		}
		// Basic authentication remains available for bootstrap/recovery. A supplied
		// client certificate must verify against the installed CA truststore.
		config.ClientAuth = tls.VerifyClientCertIfGiven
		config.ClientCAs = pool
	}
	return config, nil
}

// Recheck current trust on every request, including reused TLS connections.
// Only the verified administrator identity can use the lab's backend credential.
func (s *certificateStore) administratorIdentity(connection *tls.ConnectionState) (string, error) {
	if connection == nil || len(connection.VerifiedChains) == 0 || len(connection.PeerCertificates) == 0 {
		return "", errors.New("verified TLS administrator certificate required")
	}
	leaf := connection.PeerCertificates[0]
	user := leaf.Subject.CommonName
	if user != "admin" && user != "root" {
		return "", errors.New("client certificate is not an administrator")
	}
	s.mu.RLock()
	defer s.mu.RUnlock()
	if !s.state.Enabled {
		return "", errors.New("client certificate authentication is disabled")
	}
	roots := x509.NewCertPool()
	for _, text := range s.state.CAs {
		roots.AppendCertsFromPEM([]byte(text))
	}
	intermediates := x509.NewCertPool()
	for _, cert := range connection.PeerCertificates[1:] {
		intermediates.AddCert(cert)
	}
	_, err := leaf.Verify(x509.VerifyOptions{Roots: roots, Intermediates: intermediates, KeyUsages: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}})
	if err != nil {
		return "", fmt.Errorf("verify client against current BMC trust: %w", err)
	}
	return user, nil
}

func (s *certificateStore) installCA(text string) (string, error) {
	cert, err := parseCACertificate(text)
	if err != nil {
		return "", err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	for id, existing := range s.state.CAs {
		other, _ := parseCACertificate(existing)
		if bytes.Equal(cert.Raw, other.Raw) {
			return id, nil
		}
	}
	if len(s.state.CAs) >= 10 {
		return "", errors.New("BMC truststore is full")
	}
	next := s.copyState()
	id := strconv.Itoa(next.NextID)
	next.NextID++
	next.CAs[id] = publicChain([][]byte{cert.Raw})
	return id, s.saveState(next)
}

func (s *certificateStore) generateCSR(body csrParameters) (string, error) {
	if body.CommonName == "" {
		return "", errors.New("CommonName is required")
	}
	optional := func(value string) []string {
		if value == "" {
			return nil
		}
		return []string{value}
	}
	request := &x509.CertificateRequest{Subject: pkix.Name{CommonName: body.CommonName, Country: optional(body.Country), Locality: optional(body.City), Province: optional(body.State), Organization: optional(body.Organization), OrganizationalUnit: optional(body.OrganizationalUnit)}}
	for _, alt := range body.AlternativeNames {
		kind, value, ok := strings.Cut(alt, ":")
		value = strings.TrimSpace(value)
		if !ok || value == "" {
			return "", errors.New("invalid alternative name")
		}
		switch strings.TrimSpace(kind) {
		case "IP":
			ip := net.ParseIP(value)
			if ip == nil {
				return "", errors.New("invalid IP alternative name")
			}
			request.IPAddresses = append(request.IPAddresses, ip)
		case "DNS":
			request.DNSNames = append(request.DNSNames, value)
		default:
			return "", errors.New("unsupported alternative name type")
		}
	}
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return "", err
	}
	der, err := x509.CreateCertificateRequest(rand.Reader, request, key)
	if err != nil {
		return "", err
	}
	csr, err := x509.ParseCertificateRequest(der)
	if err != nil {
		return "", err
	}
	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		return "", err
	}
	csrPEM := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE REQUEST", Bytes: der})
	bundle := append(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER}), csrPEM...)
	s.mu.Lock()
	defer s.mu.Unlock()
	if err = atomicCertificateFile(filepath.Join(s.root, "pending-csr.pem"), bundle); err != nil {
		return "", err
	}
	s.pending, s.csr = key, csr
	return string(csrPEM), nil
}

func publicChain(chain [][]byte) string {
	var out strings.Builder
	for _, der := range chain {
		out.Write(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}))
	}
	return out.String()
}

func (s *certificateStore) cleanupCSR() {
	if err := os.Remove(filepath.Join(s.root, "pending-csr.pem")); err != nil && !os.IsNotExist(err) {
		log.Printf("BMC certificate installed, could not remove obsolete CSR: %v", err)
	}
}

func (s *certificateStore) replaceServer(text string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	var chain [][]byte
	var leaf, previous *x509.Certificate
	intermediates := x509.NewCertPool()
	for rest := bytes.TrimSpace([]byte(text)); len(rest) > 0; {
		block, tail := pem.Decode(rest)
		if block == nil || block.Type != "CERTIFICATE" || !bytes.HasPrefix(rest, []byte("-----BEGIN CERTIFICATE-----")) {
			return errors.New("server certificate input must contain certificates only")
		}
		cert, err := x509.ParseCertificate(block.Bytes)
		if err != nil {
			return err
		}
		if leaf == nil {
			leaf = cert
		} else {
			if err := previous.CheckSignatureFrom(cert); err != nil {
				return fmt.Errorf("invalid certificate chain: %w", err)
			}
			intermediates.AddCert(cert)
		}
		previous = cert
		chain = append(chain, cert.Raw)
		rest = bytes.TrimSpace(tail)
	}
	if leaf == nil || leaf.IsCA {
		return errors.New("a PEM server leaf certificate is required")
	}
	certificatePEM := publicChain(chain)
	if certificatePEM == s.certificatePEM {
		return nil
	}
	sameLeaf := bytes.Equal(leaf.Raw, s.active.Certificate[0])
	var key crypto.PrivateKey
	var name string
	if sameLeaf {
		// The active leaf already passed identity checks. Preserve any unrelated pending CSR.
		key = s.active.PrivateKey
	} else {
		if s.pending == nil || s.csr == nil {
			return errors.New("generate a CSR before replacing the server certificate")
		}
		key = s.pending
		name = s.csr.Subject.CommonName
	}
	roots := x509.NewCertPool()
	for _, ca := range s.state.CAs {
		roots.AppendCertsFromPEM([]byte(ca))
	}
	if _, err := leaf.Verify(x509.VerifyOptions{Roots: roots, Intermediates: intermediates, DNSName: name, KeyUsages: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}); err != nil {
		return fmt.Errorf("verify issued BMC certificate: %w", err)
	}
	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		return err
	}
	bundle := append([]byte(certificatePEM), pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER})...)
	active, err := tls.X509KeyPair(bundle, bundle)
	if err != nil {
		return err
	}
	if err = atomicCertificateFile(filepath.Join(s.root, "active-certificate.pem"), bundle); err != nil {
		return err
	}
	s.active = active
	s.certificatePEM = certificatePEM
	if !sameLeaf {
		s.pending = nil
		s.csr = nil
		s.cleanupCSR()
	}
	return nil
}

type csrParameters struct {
	CommonName            string
	City                  string
	Country               string
	Organization          string
	OrganizationalUnit    string
	State                 string
	AlternativeNames      []string
	CertificateCollection struct {
		ODataID string `json:"@odata.id"`
	}
}

// Credential checks for certificate administration use the BMC's real session
// service, not a public inventory GET. Tokens are consumed and deleted locally.
func (p *proxy) certificateAdministrator(request *http.Request) (bool, error) {
	if request.TLS != nil && len(request.TLS.VerifiedChains) > 0 {
		cn := request.TLS.VerifiedChains[0][0].Subject.CommonName
		if cn == "root" || cn == "admin" {
			return true, nil
		}
	}
	user, password, ok := request.BasicAuth()
	if !ok || (user != "root" && user != "admin") {
		return false, nil
	}
	target, err := p.upstreamURL(request.Context(), "/redfish/v1/SessionService/Sessions")
	if err != nil {
		return false, err
	}
	data, _ := json.Marshal(map[string]string{"UserName": user, "Password": password})
	headers := http.Header{"Content-Type": []string{"application/json"}}
	response, err := p.do(request.Context(), http.MethodPost, target, headers, data)
	if err != nil {
		return false, err
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusCreated {
		return false, nil
	}
	token, location := response.Header.Get("X-Auth-Token"), response.Header.Get("Location")
	if token == "" || !strings.HasPrefix(location, "/redfish/v1/SessionService/Sessions/") {
		return false, errors.New("BMC did not return a usable authenticated session")
	}
	cleanup, cancel := context.WithTimeout(context.WithoutCancel(request.Context()), 5*time.Second)
	defer cancel()
	target, err = p.upstreamURL(cleanup, location)
	if err != nil {
		return false, err
	}
	deleted, err := p.do(cleanup, http.MethodDelete, target, http.Header{"X-Auth-Token": []string{token}}, nil)
	if err != nil {
		return false, err
	}
	defer deleted.Body.Close()
	if deleted.StatusCode != http.StatusOK && deleted.StatusCode != http.StatusNoContent {
		return false, errors.New("could not close BMC credential-check session")
	}
	credential, err := p.administratorPassword(user)
	return credential != "", err
}

func certificateManagerPath(path string) (string, string, bool) {
	parts := strings.Split(strings.Trim(path, "/"), "/")
	if len(parts) < 6 || parts[0] != "redfish" || parts[1] != "v1" || parts[2] != "Managers" || parts[3] == "" || parts[3] == "." || parts[3] == ".." || strings.ContainsAny(parts[3], "?#%") {
		return "", "", false
	}
	if parts[4] == "Truststore" && parts[5] == "Certificates" && (len(parts) == 6 || len(parts) == 7) {
		return parts[3], "Truststore/Certificates", true
	}
	if len(parts) >= 7 && parts[4] == "NetworkProtocol" && parts[5] == "HTTPS" && parts[6] == "Certificates" && (len(parts) == 7 || len(parts) == 8) {
		return parts[3], "NetworkProtocol/HTTPS/Certificates", true
	}
	return "", "", false
}

func (p *proxy) serveCertificates(response http.ResponseWriter, request *http.Request) (bool, error) {
	path := request.URL.Path
	manager, collection, managerPath := certificateManagerPath(path)
	accountTLS := false
	var raw []byte
	if path == "/redfish/v1/AccountService" && request.Method == http.MethodPatch {
		var err error
		raw, err = io.ReadAll(io.LimitReader(request.Body, 64*1024+1))
		if err != nil {
			return true, err
		}
		if len(raw) > 64*1024 {
			writeJSONError(response, http.StatusRequestEntityTooLarge, "AccountService PATCH exceeds 64 KiB")
			return true, nil
		}
		request.Body = struct {
			io.Reader
			io.Closer
		}{bytes.NewReader(raw), request.Body}
		var fields map[string]json.RawMessage
		if json.Unmarshal(raw, &fields) == nil {
			mixed := false
			for _, key := range []string{"Oem", "OpenBMC", "AuthMethods"} {
				mixed = mixed || len(fields) > 1
				child := fields[key]
				fields = nil
				if json.Unmarshal(child, &fields) != nil {
					break
				}
			}
			if value, ok := fields["TLS"]; ok {
				if mixed || len(fields) != 1 || (string(value) != "true" && string(value) != "false") {
					writeJSONError(response, http.StatusBadRequest, "send the TLS boolean as a separate PATCH")
					return true, nil
				}
				accountTLS = true
			}
		}
	}
	if !managerPath && path != certificateService && path != generateCSRPath && path != replaceCertificatePath && !accountTLS {
		return false, nil
	}
	authorized, err := p.certificateAdministrator(request)
	if err != nil {
		return true, err
	}
	if !authorized {
		writeJSONError(response, http.StatusUnauthorized, "BMC administrator authentication required")
		return true, nil
	}
	checkManager := func(manager string) (bool, error) {
		target, err := p.upstreamURL(request.Context(), "/redfish/v1/Managers/"+manager)
		if err != nil {
			return false, err
		}
		checked, err := p.do(request.Context(), http.MethodGet, target, request.Header, nil)
		if err != nil {
			return false, err
		}
		checked.Body.Close()
		if checked.StatusCode != http.StatusOK {
			http.NotFound(response, request)
			return false, nil
		}
		return true, nil
	}
	if managerPath {
		if ok, err := checkManager(manager); !ok {
			return true, err
		}
	}
	s := p.security
	if accountTLS {
		var body struct {
			Oem struct {
				OpenBMC struct{ AuthMethods map[string]bool }
			}
		}
		json.Unmarshal(raw, &body)
		s.mu.Lock()
		defer s.mu.Unlock()
		next := s.copyState()
		next.Enabled = body.Oem.OpenBMC.AuthMethods["TLS"]
		if next.Enabled && len(next.CAs) == 0 {
			writeJSONError(response, http.StatusBadRequest, "install a CA before enabling TLS authentication")
			return true, nil
		}
		if err = s.saveState(next); err != nil {
			return true, err
		}
		return true, writeJSON(response, http.StatusOK, map[string]any{"Oem": map[string]any{"OpenBMC": map[string]any{"AuthMethods": map[string]bool{"TLS": next.Enabled}}}})
	}
	if path == certificateService && request.Method == http.MethodGet {
		return true, writeJSON(response, http.StatusOK, map[string]any{"@odata.id": path, "Id": "CertificateService", "Actions": map[string]any{"#CertificateService.GenerateCSR": map[string]string{"target": generateCSRPath}, "#CertificateService.ReplaceCertificate": map[string]string{"target": replaceCertificatePath}}})
	}
	if path == generateCSRPath && request.Method == http.MethodPost {
		var body csrParameters
		if !decodeCertificateBody(response, request, &body) {
			return true, nil
		}
		uri := body.CertificateCollection.ODataID
		manager, kind, ok := certificateManagerPath(uri)
		if !ok || kind != "NetworkProtocol/HTTPS/Certificates" || uri != "/redfish/v1/Managers/"+manager+"/"+kind {
			writeJSONError(response, http.StatusBadRequest, "CSR requires a BMC HTTPS certificate collection")
			return true, nil
		}
		if ok, err := checkManager(manager); !ok {
			return true, err
		}
		text, err := s.generateCSR(body)
		if err != nil {
			writeJSONError(response, http.StatusBadRequest, err.Error())
			return true, nil
		}
		return true, writeJSON(response, http.StatusOK, map[string]string{"CSRString": text, "CertificateCollection": body.CertificateCollection.ODataID})
	}
	if path == replaceCertificatePath && request.Method == http.MethodPost {
		var body struct {
			CertificateString string
			CertificateType   string
			CertificateUri    struct {
				ODataID string `json:"@odata.id"`
			}
		}
		if !decodeCertificateBody(response, request, &body) {
			return true, nil
		}
		manager, kind, ok := certificateManagerPath(body.CertificateUri.ODataID)
		if body.CertificateType != "PEM" || !ok || kind != "NetworkProtocol/HTTPS/Certificates" || body.CertificateUri.ODataID != "/redfish/v1/Managers/"+manager+"/"+kind+"/1" {
			writeJSONError(response, http.StatusBadRequest, "replace requires a PEM BMC HTTPS server certificate")
			return true, nil
		}
		if ok, err := checkManager(manager); !ok {
			return true, err
		}
		if err = s.replaceServer(body.CertificateString); err != nil {
			writeJSONError(response, http.StatusBadRequest, err.Error())
			return true, nil
		}
		response.Header().Set("Location", body.CertificateUri.ODataID)
		return true, writeJSON(response, http.StatusOK, map[string]any{})
	}
	if managerPath {
		prefix := "/redfish/v1/Managers/" + manager + "/" + collection
		id := strings.TrimPrefix(path, prefix)
		id = strings.TrimPrefix(id, "/")
		if collection == "NetworkProtocol/HTTPS/Certificates" && request.Method == http.MethodGet {
			if id == "" {
				return true, writeJSON(response, http.StatusOK, map[string]any{"@odata.id": path, "Members": []map[string]string{{"@odata.id": prefix + "/1"}}, "Members@odata.count": 1})
			}
			if id == "1" {
				s.mu.RLock()
				text := s.certificatePEM
				s.mu.RUnlock()
				return true, writeJSON(response, http.StatusOK, map[string]string{"@odata.id": path, "Id": "1", "CertificateString": text, "CertificateType": "PEM"})
			}
		}
		if collection == "Truststore/Certificates" {
			switch request.Method {
			case http.MethodGet:
				s.mu.RLock()
				defer s.mu.RUnlock()
				if id != "" {
					text, ok := s.state.CAs[id]
					if !ok {
						http.NotFound(response, request)
						return true, nil
					}
					return true, writeJSON(response, http.StatusOK, map[string]string{"@odata.id": path, "Id": id, "CertificateString": text, "CertificateType": "PEM"})
				}
				members := []map[string]string{}
				for i := 1; i < s.state.NextID; i++ {
					key := strconv.Itoa(i)
					if _, ok := s.state.CAs[key]; ok {
						members = append(members, map[string]string{"@odata.id": prefix + "/" + key})
					}
				}
				return true, writeJSON(response, http.StatusOK, map[string]any{"@odata.id": path, "Members": members, "Members@odata.count": len(members)})
			case http.MethodPost:
				if id != "" {
					break
				}
				var body struct {
					CertificateString string
					CertificateType   string
				}
				if !decodeCertificateBody(response, request, &body) {
					return true, nil
				}
				if body.CertificateType != "PEM" {
					writeJSONError(response, http.StatusBadRequest, "PEM CertificateType is required")
					return true, nil
				}
				key, err := s.installCA(body.CertificateString)
				if err != nil {
					writeJSONError(response, http.StatusBadRequest, err.Error())
					return true, nil
				}
				response.Header().Set("Location", prefix+"/"+key)
				return true, writeJSON(response, http.StatusOK, map[string]string{"@odata.id": prefix + "/" + key, "Id": key})
			case http.MethodDelete:
				if id == "" {
					break
				}
				s.mu.Lock()
				defer s.mu.Unlock()
				if _, ok := s.state.CAs[id]; !ok {
					http.NotFound(response, request)
					return true, nil
				}
				next := s.copyState()
				delete(next.CAs, id)
				if err = s.saveState(next); err != nil {
					return true, err
				}
				response.WriteHeader(http.StatusNoContent)
				return true, nil
			}
		}
	}
	http.NotFound(response, request)
	return true, nil
}

func decodeCertificateBody(response http.ResponseWriter, request *http.Request, value any) bool {
	data, err := io.ReadAll(io.LimitReader(request.Body, 64*1024+1))
	if err != nil || len(data) > 64*1024 || json.Unmarshal(data, value) != nil {
		writeJSONError(response, http.StatusBadRequest, "invalid or oversized certificate request")
		return false
	}
	return true
}
