// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT

// Batch a downloaded BFB into writes sized for the virtual RShim FIFO.
package main

import (
	"fmt"
	"io"
	"os"
	"os/exec"
)

func transfer(input io.Reader, destination string, downloadResult <-chan error) (err error) {
	var output *os.File
	defer func() {
		if output != nil {
			if closeErr := output.Close(); err == nil {
				err = closeErr
			}
		}
	}()
	buffer := make([]byte, 128*1024)
	for {
		n, readErr := io.ReadFull(input, buffer)
		if readErr != nil && readErr != io.EOF && readErr != io.ErrUnexpectedEOF {
			return readErr
		}
		if readErr != nil {
			if downloadErr := <-downloadResult; downloadErr != nil {
				return fmt.Errorf("download failed: %w", downloadErr)
			}
		}
		if n > 0 {
			if output == nil {
				output, err = os.OpenFile(destination, os.O_WRONLY, 0)
				if err != nil {
					return err
				}
			}
			written, writeErr := output.Write(buffer[:n])
			if writeErr != nil {
				return writeErr
			}
			if written != n {
				return io.ErrShortWrite
			}
		}
		if readErr != nil {
			if output == nil {
				return fmt.Errorf("empty BFB download")
			}
			return nil
		}
	}
}

func main() {
	if len(os.Args) < 3 {
		fmt.Fprintln(os.Stderr, "usage: nico-bfb-writer DESTINATION CURL_ARGUMENTS...")
		os.Exit(2)
	}
	reader, writer := io.Pipe()
	command := exec.Command("curl", os.Args[2:]...)
	command.Stdout, command.Stderr, command.Stdin = writer, os.Stderr, os.Stdin
	result := make(chan error, 1)
	go func() {
		runErr := command.Run()
		result <- runErr
		writer.Close()
	}()
	if err := transfer(reader, os.Args[1], result); err != nil {
		reader.Close()
		fmt.Fprintln(os.Stderr, "BFB transfer:", err)
		os.Exit(1)
	}
}
