# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Bounded retries for read-only DPF observations, never lifecycle mutations."""
import json
import subprocess
import time


class PendingObservation(RuntimeError):
    """A valid observation does not yet contain the required controller state."""


def detail(error):
    output = getattr(error, 'stderr', None) or getattr(error, 'stdout', None) or ''
    if isinstance(output, bytes):
        output = output.decode(errors='replace')
    return f'{error}: {output.strip()[:2000]}' if output else str(error)


def retryable_read(error):
    if isinstance(error, (PendingObservation, subprocess.TimeoutExpired, json.JSONDecodeError)):
        return True
    if not isinstance(error, subprocess.CalledProcessError):
        return False
    message = detail(error).lower()
    # Authentication/configuration failures can also mention a failed connection.
    if any(term in message for term in (
            'forbidden', 'unauthorized', 'permission denied', 'access denied',
            'x509:', 'certificate', 'invalid configuration', 'no configuration',
            'no context exists', 'current-context', 'not logged in',
            'provide credentials', 'authentication failed', 'unknown flag',
            "doesn't have a resource type", 'command not found')):
        return False
    return any(term in message for term in (
        'connection refused', 'connection reset', 'connection closed',
        'connection timed out', 'i/o timeout', 'context deadline exceeded',
        'tls handshake timeout', 'ssh handshake failed', 'temporary ssh failure',
        'no route to host', 'network is unreachable', 'unexpected eof',
        'serviceunavailable', 'service unavailable', 'server is currently unable',
        'too many requests', 'transport is closing', 'unable to connect to the server'))


def retry_read(read, *, deadline, description, interval=2):
    last_error = None

    def expired(error):
        return TimeoutError(f'{description} did not recover before the deadline; '
                            f'last observation: {detail(error)}')

    while True:
        if last_error is not None and time.monotonic() >= deadline:
            raise expired(last_error) from last_error
        try:
            return read()
        except (PendingObservation, subprocess.CalledProcessError, subprocess.TimeoutExpired,
                json.JSONDecodeError) as error:
            if not retryable_read(error):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise expired(error) from error
            last_error = error
            time.sleep(min(interval, remaining))
