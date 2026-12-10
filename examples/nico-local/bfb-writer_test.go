// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"testing"
)

func TestTransferRequiresSuccessfulDownload(t *testing.T) {
	root := t.TempDir()
	dest := filepath.Join(root, "boot")
	if err := os.WriteFile(dest, nil, 0600); err != nil {
		t.Fatal(err)
	}
	result := make(chan error, 1)
	result <- errors.New("curl failed")
	if err := transfer(bytes.NewReader([]byte("partial")), dest, result); err == nil {
		t.Fatal("accepted failed download")
	}
	if data, err := os.ReadFile(dest); err != nil || len(data) != 0 {
		t.Fatalf("failed download wrote %q: %v", data, err)
	}
	result = make(chan error, 1)
	result <- nil
	want := bytes.Repeat([]byte("b"), 128*1024+37)
	if err := transfer(bytes.NewReader(want), dest, result); err != nil {
		t.Fatal(err)
	}
	if got, err := os.ReadFile(dest); err != nil || !bytes.Equal(got, want) {
		t.Fatalf("output mismatch: %v", err)
	}
}
