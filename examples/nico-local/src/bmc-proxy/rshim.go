// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT

package main

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/NVIDIA/vmctl/internal/installermedia"
	"github.com/NVIDIA/vmctl/internal/subprocess"
)

// Match the core RShim boot stream's maximum configuration trailer size.
const maxRshimConfigBytes = 1 << 20

// rshimInstaller models the BMC's own RShim installation service. The real
// vendor installer writes the paired DPU's disk through the core RShim device.
// This journal belongs to the guest BMC; vmctl owns its boot media in SQLite.
type rshimInstaller struct {
	root   string
	digest string
	client *http.Client
	mu     sync.Mutex
	closed bool
	job    installermedia.Status
	cancel context.CancelFunc
	done   chan struct{}
	run    func(context.Context, string, string, string) error
}

func newRshimInstaller(root string, pin []byte, client *http.Client) (*rshimInstaller, error) {
	var selected struct {
		SHA256 string `json:"sha256"`
	}
	if err := json.Unmarshal(pin, &selected); err != nil {
		return nil, fmt.Errorf("decode stock BFB pin: %w", err)
	}
	digest, err := hex.DecodeString(selected.SHA256)
	if err != nil || len(digest) != sha256.Size {
		return nil, errors.New("stock BFB pin requires a 64-character SHA256 digest")
	}
	if err := os.MkdirAll(root, 0700); err != nil { // #nosec G703 -- The caller builds root beneath guest-owned /var/lib/nico-local/rshim after validating the instance as canonical 1..8.
		return nil, fmt.Errorf("create RShim installation journal: %w", err)
	}
	downloadClient := *client
	downloadClient.Timeout = 20 * time.Minute
	r := &rshimInstaller{root: root, digest: selected.SHA256, client: &downloadClient,
		job: installermedia.Status{Phase: "waiting"}, run: runBFBInstall}
	raw, err := os.ReadFile(filepath.Join(root, "installation.json")) // #nosec G304 G703 -- Fixed journal name under private guest state for the validated instance; no request path enters root.
	if errors.Is(err, os.ErrNotExist) {
		return r, nil
	}
	if err != nil {
		return nil, fmt.Errorf("read RShim installation journal: %w", err)
	}
	if err := json.Unmarshal(raw, &r.job); err != nil {
		return nil, fmt.Errorf("decode RShim installation journal: %w", err)
	}
	if err := r.job.Validate(); err != nil {
		return nil, err
	}
	if r.job.Phase == "installing" || r.job.Phase == "waiting" {
		r.job.Phase, r.job.Error = "failed", "BMC restarted during installation; resubmit the provisioning request"
		if err := r.save(); err != nil {
			return nil, err
		}
	}
	return r, nil
}

func (r *rshimInstaller) status() installermedia.Status {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.job
}

// save is called with the mutex held (or before the worker is published).
func (r *rshimInstaller) save() error {
	raw, err := json.Marshal(r.job)
	if err != nil {
		return fmt.Errorf("encode RShim installation journal: %w", err)
	}
	path := filepath.Join(r.root, "installation.json")
	file, err := os.OpenFile(path+".new", os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0600) // #nosec G304 -- Fixed journal staging name under the instance's root-controlled 0700 directory; access is serialized.
	if err != nil {
		return fmt.Errorf("stage RShim installation journal: %w", err)
	}
	_, writeErr := file.Write(raw)
	if err := errors.Join(writeErr, file.Sync(), file.Close()); err != nil {
		return fmt.Errorf("persist RShim installation journal: %w", err)
	}
	if err := os.Rename(path+".new", path); err != nil {
		return fmt.Errorf("publish RShim installation journal: %w", err)
	}
	return syncDirectory(r.root)
}

func (r *rshimInstaller) start(selection dpfSelection, config []byte) (installermedia.Status, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.closed {
		return installermedia.Status{}, errors.New("RShim installer is closed")
	}
	identity := sha256.Sum256([]byte(selection.bfbURL + "\x00" + selection.configURL + "\x00" + string(config)))
	id := hex.EncodeToString(identity[:16])
	// Preserve successful-request idempotency: an HTTP retry must not reflash
	// an installed DPU. Failed attempts, including BMC recovery, can be retried.
	if r.job.RequestID == id && r.job.Phase == "booted" {
		return r.job, nil
	}
	if r.done != nil {
		select {
		case <-r.done:
		default:
			if r.job.RequestID == id {
				return r.job, nil
			}
			return installermedia.Status{}, errors.New("another RShim installation is still running")
		}
	}
	if len(config) == 0 || len(config) > maxRshimConfigBytes {
		return installermedia.Status{}, errors.New("RShim installation requires a bounded, non-empty bf.cfg")
	}
	configPath := filepath.Join(r.root, "bf.cfg")
	if err := os.WriteFile(configPath, config, 0600); err != nil {
		return installermedia.Status{}, fmt.Errorf("stage DPF bf.cfg: %w", err)
	}
	previous := r.job
	r.job = installermedia.Status{RequestID: id, Phase: "installing"}
	if err := r.save(); err != nil {
		r.job = previous
		return installermedia.Status{}, err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Minute)
	done := make(chan struct{})
	r.cancel, r.done = cancel, done
	go func() {
		defer cancel()
		err := r.install(ctx, selection.bfbURL, configPath)
		r.mu.Lock()
		defer r.mu.Unlock()
		// Publish completion before releasing the mutex so a failed status is
		// immediately retryable, and close only this attempt's channel.
		defer close(done)
		if err != nil {
			log.Printf("bmc-proxy: stock BFB installation failed: %v", err)
			r.job.Phase, r.job.Error = "failed", "RShim installation failed; inspect the BMC installation log"
		} else {
			r.job.Phase = "booted"
		}
		if err := r.save(); err != nil {
			r.job.Phase, r.job.Error = "failed", "Cannot persist RShim installation result"
			log.Printf("bmc-proxy: persist RShim result: %v", err)
		}
	}()
	return r.job, nil
}

func (r *rshimInstaller) close() {
	r.mu.Lock()
	r.closed = true
	cancel, done := r.cancel, r.done
	r.mu.Unlock()
	if cancel != nil {
		cancel()
		<-done
	}
}

func (r *rshimInstaller) install(ctx context.Context, url, config string) error {
	image := filepath.Join(r.root, "stock.bfb")
	if err := r.download(ctx, url, image); err != nil {
		return err
	}
	return r.run(ctx, image, config, filepath.Join(r.root, "bfb-install.log"))
}

func hashFile(path string) (digest string, result error) {
	file, err := os.Open(path) // #nosec G304 -- The sole caller supplies the fixed stock.bfb cache path under private instance state.
	if err != nil {
		return "", err
	}
	defer func() { result = errors.Join(result, file.Close()) }()
	hash := sha256.New()
	if _, err := io.Copy(hash, file); err != nil {
		return "", err
	}
	return hex.EncodeToString(hash.Sum(nil)), nil
}

func (r *rshimInstaller) download(ctx context.Context, url, path string) (result error) {
	if digest, err := hashFile(path); err == nil {
		if digest != r.digest {
			return fmt.Errorf("cached BFB checksum mismatch: expected %s, found %s", r.digest, digest)
		}
		return nil
	} else if !errors.Is(err, os.ErrNotExist) {
		return fmt.Errorf("verify cached stock BFB: %w", err)
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return fmt.Errorf("create stock BFB download: %w", err)
	}
	response, err := r.client.Do(request)
	if err != nil {
		return fmt.Errorf("download selected stock BFB: %w", err)
	}
	defer func() { result = errors.Join(result, response.Body.Close()) }()
	if response.StatusCode != http.StatusOK {
		return fmt.Errorf("download selected stock BFB: HTTP %d", response.StatusCode)
	}
	file, err := os.CreateTemp(r.root, ".stock-bfb-")
	if err != nil {
		return err
	}
	defer func() {
		if err := os.Remove(file.Name()); err != nil && !errors.Is(err, os.ErrNotExist) {
			result = errors.Join(result, err)
		}
	}()
	hash := sha256.New()
	const limit = 4 << 30
	size, copyErr := io.Copy(io.MultiWriter(file, hash), io.LimitReader(response.Body, limit+1))
	if err := errors.Join(copyErr, file.Sync(), file.Close()); err != nil {
		return fmt.Errorf("stage stock BFB: %w", err)
	}
	if size > limit {
		return errors.New("stock BFB exceeds 4 GiB")
	}
	digest := hex.EncodeToString(hash.Sum(nil))
	if digest != r.digest {
		return fmt.Errorf("selected BFB checksum mismatch: expected %s, found %s", r.digest, digest)
	}
	if err := os.Rename(file.Name(), path); err != nil {
		return fmt.Errorf("publish verified stock BFB: %w", err)
	}
	return syncDirectory(r.root)
}

// The released bfb-install may exit zero after CRITICAL ERROR or after the
// installer reboots. Require the real installed OS's ready marker separately.
func rshimBootLog(reader io.Reader) (ready bool, result error) {
	scanner := bufio.NewScanner(reader)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if strings.HasPrefix(line, "ERR[") || strings.Contains(line, "CRITICAL ERROR") {
			return false, errors.New("RShim reported a boot or installation error")
		}
		if strings.HasPrefix(line, "INFO[") && strings.HasSuffix(line, "]: DPU is ready") {
			ready = true
		}
	}
	return ready, scanner.Err()
}

func runBFBInstall(ctx context.Context, image, config, logPath string) (result error) {
	output, err := os.OpenFile(logPath, os.O_CREATE|os.O_TRUNC|os.O_RDWR, 0600) // #nosec G304 -- install supplies the fixed bfb-install.log path under private instance state, never a request filename.
	if err != nil {
		return err
	}
	defer func() { result = errors.Join(result, output.Close()) }()
	if err := subprocess.Run(ctx, subprocess.Spec{
		Operation: "install stock BFB", Executable: "bfb-install",
		Arguments: []string{"--bfb", image, "--config", config, "--rshim", "rshim0"},
		Stdout:    output, Stderr: output,
	}); err != nil {
		return fmt.Errorf("vendor bfb-install failed: %w", err)
	}
	if _, err := output.Seek(0, io.SeekStart); err != nil {
		return err
	}
	ready, err := rshimBootLog(output)
	if err != nil {
		return err
	}
	for !ready {
		select {
		case <-ctx.Done():
			return fmt.Errorf("wait for installed DPU ready marker: %w", ctx.Err())
		case <-time.After(time.Second):
		}
		misc, err := os.Open("/dev/rshim0/misc")
		if err != nil {
			return fmt.Errorf("read RShim boot state: %w", err)
		}
		ready, err = rshimBootLog(misc)
		if err := errors.Join(err, misc.Close()); err != nil {
			return err
		}
	}
	return nil
}

func syncDirectory(path string) (result error) {
	directory, err := os.Open(path) // #nosec G304 -- The caller supplies the private installer-store directory for fsync, not an HTTP request path.
	if err != nil {
		return fmt.Errorf("open installer store for synchronization: %w", err)
	}
	defer func() {
		if err := directory.Close(); err != nil {
			result = errors.Join(result, fmt.Errorf("close installer store: %w", err))
		}
	}()
	if err := directory.Sync(); err != nil {
		return fmt.Errorf("synchronize installer store: %w", err)
	}
	return nil
}
