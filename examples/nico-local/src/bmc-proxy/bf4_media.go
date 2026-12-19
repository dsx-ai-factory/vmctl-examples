// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

const bf4Inventory = "/redfish/v1/UpdateService/FirmwareInventory/BlueField_OS_"
const bf4Tasks = "/redfish/v1/TaskService/Tasks/bf4-"
const bf4Shim = "/usr/local/libexec/vm-bmc-virsh"

type bf4Transfer struct {
	mu        sync.Mutex
	directory string
	running   string
}

type mediaReceipt struct {
	ID       string `json:"id"`
	SHA256   string `json:"sha256"`
	Size     int64  `json:"size_bytes"`
	Inserted bool   `json:"inserted"`
}

type transferRecord struct {
	Key     string
	Slot    string
	Receipt mediaReceipt
	Failure string
}

func (b *bf4Transfer) record(key string) (transferRecord, error) {
	var r transferRecord
	data, err := os.ReadFile(filepath.Join(b.directory, key+".json"))
	if err == nil {
		err = json.Unmarshal(data, &r)
	}
	return r, err
}

func (b *bf4Transfer) save(key string, r transferRecord) error {
	data, err := json.Marshal(r)
	if err != nil {
		return err
	}
	tmp := filepath.Join(b.directory, key+".tmp")
	if err = os.WriteFile(tmp, data, 0600); err != nil {
		return err
	}
	return os.Rename(tmp, filepath.Join(b.directory, key+".json"))
}

func bf4DownloadURL(raw, slot string) (string, error) {
	u, err := url.Parse("https://" + strings.TrimPrefix(raw, "https://"))
	if err != nil || u.Host != dpfBFBRegistry || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.RawPath != "" || path.Clean(u.Path) != u.Path || !strings.HasPrefix(u.Path, "/bfb/") || !strings.HasSuffix(u.Path, ".iso") {
		return "", errors.New("invalid BF4 registry image URI")
	}
	if (slot == "CONFIG") != strings.HasPrefix(u.Path, "/bfb/user-data/") {
		return "", errors.New("image does not match the requested slot")
	}
	return u.String(), nil
}

func (b *bf4Transfer) start(client *http.Client, slot, uri string) (string, error) {
	source, err := bf4DownloadURL(uri, slot)
	if err != nil {
		return "", err
	}
	key := fmt.Sprintf("%x", sha256.Sum256([]byte(source)))
	b.mu.Lock()
	defer b.mu.Unlock()
	if err = os.MkdirAll(b.directory, 0700); err != nil {
		return "", err
	}
	if r, err := b.record(slot); err == nil && r.Key == key && r.Receipt.ID != "" {
		return key, nil
	}
	if b.running == key {
		return key, nil
	}
	if b.running != "" {
		return "", errors.New("another BF4 transfer is in progress")
	}
	r := transferRecord{Key: key, Slot: slot}
	if err = b.save(key, r); err != nil {
		return "", err
	}
	b.running = key
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 45*time.Minute)
		defer cancel()
		receipt, err := b.download(ctx, client, source)
		b.mu.Lock()
		defer b.mu.Unlock()
		defer func() { b.running = "" }()
		if err == nil {
			r.Receipt = receipt
			err = b.replaceSlot(ctx, r)
		}
		if err != nil {
			if receipt.ID != "" {
				if _, cleanupErr := bf4Command(ctx, "media-destroy", receipt.ID); cleanupErr != nil {
					err = errors.Join(err, cleanupErr)
				}
			}
			r.Failure = err.Error()
		}
		if err := b.save(key, r); err != nil {
			fmt.Fprintf(os.Stderr, "persist BF4 task: %v\n", err)
		}
	}()
	return key, nil
}

// replaceSlot publishes the new receipt only after the previous medium is
// ejected. A reprovision must never boot with two generations of seed data.
func (b *bf4Transfer) replaceSlot(ctx context.Context, next transferRecord) error {
	previous, err := b.slotState(ctx, next.Slot)
	if err != nil {
		return err
	}
	if previous.ID == next.Receipt.ID {
		return b.save(next.Slot, next)
	}
	if previous.Inserted {
		if _, err := bf4Command(ctx, "media-eject", previous.ID); err != nil {
			return err
		}
	}
	if err := b.save(next.Slot, next); err != nil {
		if previous.Inserted {
			_, restoreErr := bf4Command(ctx, "media-insert", previous.ID)
			return errors.Join(err, restoreErr)
		}
		return err
	}
	if previous.ID != "" {
		if _, err := bf4Command(ctx, "media-destroy", previous.ID); err != nil {
			fmt.Fprintf(os.Stderr, "remove superseded BF4 medium: %v\n", err)
		}
	}
	return nil
}

func (b *bf4Transfer) download(ctx context.Context, client *http.Client, source string) (mediaReceipt, error) {
	var receipt mediaReceipt
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, source, nil)
	if err != nil {
		return receipt, err
	}
	transport := &http.Client{Transport: client.Transport, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	resp, err := transport.Do(req)
	if err != nil {
		return receipt, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return receipt, fmt.Errorf("download returned %s", resp.Status)
	}
	const limit int64 = 4 << 30
	if resp.ContentLength > limit {
		return receipt, errors.New("installer exceeds media broker capacity")
	}
	f, err := os.CreateTemp(b.directory, "transfer-*.iso")
	if err != nil {
		return receipt, err
	}
	defer os.Remove(f.Name())
	n, err := io.Copy(f, io.LimitReader(resp.Body, limit+1))
	closeErr := f.Close()
	if err != nil {
		return receipt, err
	}
	if closeErr != nil {
		return receipt, closeErr
	}
	if n <= 0 || n > limit || (resp.ContentLength >= 0 && n != resp.ContentLength) {
		return receipt, errors.New("invalid downloaded media length")
	}
	data, err := exec.CommandContext(ctx, bf4Shim, "media-import", "power-target", f.Name()).Output()
	if err != nil {
		return receipt, fmt.Errorf("BF4 media import failed: %w", err)
	}
	if err = json.Unmarshal(data, &receipt); err != nil {
		return receipt, err
	}
	if receipt.ID == "" || receipt.Size != n || len(receipt.SHA256) != 64 {
		return receipt, errors.New("invalid BF4 media receipt")
	}
	return receipt, nil
}

func (p *proxy) serveBF4Transfer(w http.ResponseWriter, r *http.Request, body []byte) (bool, error) {
	b := p.bf4Media
	if b == nil {
		return false, nil
	}
	target := r.URL.Path
	slots := map[string]string{bf4Inventory + "Image_CPU_0": "IMAGE", bf4Inventory + "Config_CPU_0": "CONFIG"}
	slot := slots[target]
	key := strings.TrimPrefix(target, bf4Tasks)
	task := strings.HasPrefix(target, bf4Tasks) && len(key) == 64 && strings.Trim(key, "0123456789abcdef") == ""
	var update struct {
		Targets          []string
		ImageURI         string
		TransferProtocol string
	}
	if target == simpleUpdatePath && r.Method == http.MethodPost && json.Unmarshal(body, &update) == nil && len(update.Targets) == 1 {
		slot = slots["/"+strings.TrimPrefix(update.Targets[0], "/")]
	}
	drive := target == bf4Drives || strings.HasPrefix(target, bf4Drives+"/")
	if slot == "" && !task && !drive && target != bf4Settings && target != bf4Reset {
		return false, nil
	}
	ok, err := p.certificateAdministrator(r)
	if err != nil {
		return true, err
	}
	if !ok {
		writeJSONError(w, http.StatusUnauthorized, "administrator authentication required")
		return true, nil
	}
	if drive {
		b.mu.Lock()
		defer b.mu.Unlock()
		return true, b.serveDrive(w, r, body)
	}
	if target == bf4Settings {
		b.mu.Lock()
		defer b.mu.Unlock()
		return true, b.serveSettings(w, r, body)
	}
	if target == bf4Reset {
		var action struct{ ResetType string }
		if r.Method != http.MethodPost || json.Unmarshal(body, &action) != nil {
			writeJSONError(w, 400, "invalid BF4 chassis reset")
			return true, nil
		}
		op := map[string]string{"ArmReset": "reset", "ArmShutdown": "shutdown"}[action.ResetType]
		if op == "" {
			writeJSONError(w, 400, "unsupported BF4 chassis reset")
			return true, nil
		}
		if _, err := bf4Command(r.Context(), op); err != nil {
			return true, err
		}
		return true, writeJSON(w, 200, action)
	}
	if task && r.Method == http.MethodGet {
		b.mu.Lock()
		record, err := b.record(key)
		running := b.running == key
		b.mu.Unlock()
		if os.IsNotExist(err) {
			http.NotFound(w, r)
			return true, nil
		}
		if err != nil {
			return true, err
		}
		state, percent := "Running", 0
		if record.Failure != "" || (!running && record.Receipt.ID == "") {
			state = "Exception"
		} else if record.Receipt.ID != "" {
			state = "Completed"
			percent = 100
		}
		return true, writeJSON(w, 200, map[string]any{"Id": "bf4-" + key, "TaskState": state, "PercentComplete": percent, "Messages": []map[string]string{{"Message": record.Failure}}})
	}
	if slot != "" && r.Method == http.MethodGet {
		record, err := b.record(slot)
		if err != nil && !os.IsNotExist(err) {
			return true, err
		}
		version := "Empty"
		if record.Receipt.ID != "" {
			version = record.Receipt.SHA256
		}
		return true, writeJSON(w, 200, map[string]string{"@odata.id": target, "Id": path.Base(target), "Version": version})
	}
	if target == simpleUpdatePath && r.Method == http.MethodPost && strings.EqualFold(update.TransferProtocol, "HTTPS") {
		key, err := b.start(p.registry, slot, update.ImageURI)
		if err != nil {
			writeJSONError(w, 400, err.Error())
			return true, nil
		}
		w.Header().Set("Location", bf4Tasks+key)
		return true, writeJSON(w, 202, map[string]string{"Id": "bf4-" + key, "@odata.id": bf4Tasks + key})
	}
	w.WriteHeader(http.StatusMethodNotAllowed)
	return true, nil
}

const bf4Drives = "/redfish/v1/Managers/BlueField_BMC_0/VirtualMedia"
const bf4Settings = "/redfish/v1/Systems/BlueField_0/Settings"
const bf4Reset = "/redfish/v1/Chassis/BlueField_0/Actions/Oem/NvidiaChassis.Reset"

func bf4Command(ctx context.Context, op string, args ...string) ([]byte, error) {
	argv := append([]string{op, "power-target"}, args...)
	cmd := exec.CommandContext(ctx, bf4Shim, argv...)
	out, err := cmd.Output()
	if err != nil {
		return nil, fmt.Errorf("BF4 broker %s: %w", op, err)
	}
	return out, nil
}

func (b *bf4Transfer) slotState(ctx context.Context, slot string) (mediaReceipt, error) {
	rec, err := b.record(slot)
	if os.IsNotExist(err) {
		return mediaReceipt{}, nil
	}
	if err != nil {
		return mediaReceipt{}, err
	}
	out, err := bf4Command(ctx, "media-state")
	if err != nil {
		return mediaReceipt{}, err
	}
	var media []mediaReceipt
	if err := json.Unmarshal(out, &media); err != nil {
		return mediaReceipt{}, err
	}
	for _, item := range media {
		if item.ID == rec.Receipt.ID && item.SHA256 == rec.Receipt.SHA256 {
			return item, nil
		}
	}
	return mediaReceipt{}, errors.New("BF4 media receipt does not match a bound device")
}

func (b *bf4Transfer) serveDrive(w http.ResponseWriter, r *http.Request, body []byte) error {
	if r.URL.Path == bf4Drives && r.Method == http.MethodGet {
		return writeJSON(w, 200, map[string]any{"@odata.id": bf4Drives, "Members@odata.count": 2, "Members": []map[string]string{{"@odata.id": bf4Drives + "/IMAGE"}, {"@odata.id": bf4Drives + "/CONFIG"}}})
	}
	parts := strings.Split(strings.TrimPrefix(r.URL.Path, bf4Drives+"/"), "/")
	slot := parts[0]
	if slot != "IMAGE" && slot != "CONFIG" {
		http.NotFound(w, r)
		return nil
	}
	resource := bf4Drives + "/" + slot
	lower := strings.ToLower(slot)
	source := "file:///media/bf_arm_os/" + lower + "/" + lower + ".iso"
	medium, err := b.slotState(r.Context(), slot)
	if err != nil {
		return err
	}
	switch {
	case len(parts) == 1 && r.Method == http.MethodGet:
	case len(parts) == 3 && parts[1] == "Actions" && r.Method == http.MethodPost:
		switch parts[2] {
		case "VirtualMedia.InsertMedia":
			var request struct{ Image, TransferMethod string }
			if json.Unmarshal(body, &request) != nil || request.Image != source || request.TransferMethod != "Stream" || medium.ID == "" {
				writeJSONError(w, 400, "expected the transferred BF4 medium")
				return nil
			}
			if !medium.Inserted {
				if _, err := bf4Command(r.Context(), "media-insert", medium.ID); err != nil {
					return err
				}
			}
		case "VirtualMedia.EjectMedia":
			if medium.Inserted {
				if _, err := bf4Command(r.Context(), "media-eject", medium.ID); err != nil {
					return err
				}
			}
		default:
			http.NotFound(w, r)
			return nil
		}
		medium, err = b.slotState(r.Context(), slot)
		if err != nil {
			return err
		}
	default:
		w.WriteHeader(http.StatusMethodNotAllowed)
		return nil
	}
	var image any
	if medium.Inserted {
		image = source
	}
	return writeJSON(w, 200, map[string]any{"@odata.id": resource, "Id": slot, "Inserted": medium.Inserted, "Image": image, "WriteProtected": true})
}

func (b *bf4Transfer) serveSettings(w http.ResponseWriter, r *http.Request, body []byte) error {
	if r.Method != http.MethodGet && r.Method != http.MethodPatch {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return nil
	}
	if r.Method == http.MethodPatch {
		var update struct {
			Boot struct{ BootSourceOverrideTarget, BootSourceOverrideEnabled string }
		}
		if json.Unmarshal(body, &update) != nil {
			writeJSONError(w, 400, "invalid boot settings")
			return nil
		}
		switch {
		case update.Boot.BootSourceOverrideTarget == "None" && update.Boot.BootSourceOverrideEnabled == "Disabled":
			if _, err := bf4Command(r.Context(), "boot-default"); err != nil {
				return err
			}
		case update.Boot.BootSourceOverrideTarget == "Usb" && update.Boot.BootSourceOverrideEnabled == "Once":
			m, err := b.slotState(r.Context(), "IMAGE")
			if err != nil {
				return err
			}
			if !m.Inserted {
				writeJSONError(w, 409, "BF4 installer is not inserted")
				return nil
			}
			if _, err := bf4Command(r.Context(), "boot-once-media", m.ID); err != nil {
				return err
			}
		default:
			writeJSONError(w, 400, "unsupported BF4 boot override")
			return nil
		}
	}
	out, err := bf4Command(r.Context(), "boot-selection")
	if err != nil {
		return err
	}
	var selected struct {
		Pending struct {
			Device string `json:"boot_device"`
			ID     string `json:"media_id"`
		}
	}
	if err = json.Unmarshal(out, &selected); err != nil {
		return err
	}
	target, enabled := "None", "Disabled"
	if selected.Pending.Device == "media" {
		m, err := b.slotState(r.Context(), "IMAGE")
		if err != nil {
			return err
		}
		if selected.Pending.ID != m.ID {
			return errors.New("boot target is not the BF4 OS medium")
		}
		target, enabled = "Usb", "Once"
	}
	return writeJSON(w, 200, map[string]any{"Boot": map[string]string{"BootSourceOverrideTarget": target, "BootSourceOverrideEnabled": enabled}})
}
