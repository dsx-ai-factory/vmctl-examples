// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
// SPDX-License-Identifier: MIT

package main

import (
	"testing"
)

func TestBF4MediaSourceIsBoundToDPFRegistry(t *testing.T) {
	for _, tc := range []struct {
		slot, uri string
		valid     bool
	}{
		{"IMAGE", dpfBFBRegistry + "/bfb/bf4-os.iso", true},
		{"CONFIG", "https://" + dpfBFBRegistry + "/bfb/user-data/board-id/seed.iso", true},
		{"IMAGE", dpfBFBRegistry + "/bfb/user-data/board-id/seed.iso", false},
		{"CONFIG", dpfBFBRegistry + "/bfb/installer.iso", false},
		{"IMAGE", dpfBFBRegistry + "/bfb/../outside.iso", false},
		{"IMAGE", dpfBFBRegistry + "/bfb/%2e%2e/outside.iso", false},
		{"IMAGE", "example.org/bfb/installer.iso", false},
		{"IMAGE", dpfBFBRegistry + "/bfb/installer.iso?redirect=1", false},
	} {
		_, err := bf4DownloadURL(tc.uri, tc.slot)
		if (err == nil) != tc.valid {
			t.Errorf("%s %q: %v", tc.slot, tc.uri, err)
		}
	}
}
