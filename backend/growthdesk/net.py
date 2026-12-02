"""HTTPS helpers for the optional free market-data connections."""
from __future__ import annotations

import socket
import ssl
from urllib.error import URLError
from urllib.request import urlopen


def open_https(request, *, timeout: int):
    """Use the system trust store, with a bundled CA fallback for packaged Python."""
    try:
        return urlopen(request, timeout=timeout)
    except URLError as error:
        if not isinstance(error.reason, ssl.SSLCertVerificationError):
            raise
        try:
            import certifi
        except ImportError:
            raise error from None
        context = ssl.create_default_context(cafile=certifi.where())
        return urlopen(request, timeout=timeout, context=context)


def connection_problem(error: Exception) -> str:
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "TLS certificate verification failed"
    if isinstance(reason, ssl.SSLError):
        return "TLS handshake failed"
    if isinstance(reason, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "connection timed out"
    if isinstance(reason, ConnectionRefusedError):
        return "connection refused"
    if isinstance(reason, OSError):
        return "network connection failed"
    return "connection failed"
