"""Small shared helpers: HTTP, TCP probes, console output, prompts. Standard library only."""
from __future__ import annotations

import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from typing import Dict, Optional, Tuple

USER_AGENT = "plex-doctor/0.1"

# ---------------------------------------------------------------- console

_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
if os.name == "nt" and _COLOR:
    os.system("")  # enables ANSI escape processing on Windows 10+ consoles

_CODES = {"red": "31", "yellow": "33", "green": "32", "cyan": "36", "grey": "90", "bold": "1"}


def color(text: str, name: str) -> str:
    if not _COLOR:
        return text
    return "\033[%sm%s\033[0m" % (_CODES.get(name, "0"), text)


def say(msg: str = "", name: Optional[str] = None) -> None:
    print(color(msg, name) if name else msg, flush=True)


INTERACTIVE = sys.stdin.isatty()


def ask_yes_no(question: str, default: bool = False) -> bool:
    if not INTERACTIVE:
        return default
    suffix = " [Y/n] " if default else " [y/N] "
    while True:
        ans = input(question + suffix).strip().lower()
        if not ans:
            return default
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False


def ask_text(question: str, default: str = "") -> str:
    if not INTERACTIVE:
        return default
    ans = input("%s%s: " % (question, " [%s]" % default if default else "")).strip()
    return ans or default


def ask_name(question: str, proposed: str) -> str:
    """Ask for a new file/folder name. Returns '' to skip.
    Enter (or a habitual 'y'/'yes') accepts the proposal; 's'/'n' skips. Anything shorter than 4 characters or
    containing characters Windows forbids is refused, so a stray answer can never become a folder name."""
    if not INTERACTIVE:
        return proposed
    print(question)
    print("  proposed: %s" % proposed)
    while True:
        ans = input("  Enter = use the proposed name, or type a different name, or 's' to skip: ").strip()
        if not ans or ans.lower() in ("y", "yes"):
            return proposed
        if ans.lower() in ("s", "skip", "n", "no"):
            return ""
        if len(ans) < 4 or any(ch in ans for ch in '<>:"/\\|?*') or ans.endswith((".", " ")):
            print("  '%s' isn't a usable name; try again." % ans)
            continue
        return ans


def ask_choice(question: str, options: list, default: int = 0) -> int:
    """Numbered menu. Returns the chosen index."""
    if not INTERACTIVE or len(options) == 1:
        return default
    for i, opt in enumerate(options, 1):
        print("  %d) %s" % (i, opt))
    while True:
        ans = input("%s [%d]: " % (question, default + 1)).strip()
        if not ans:
            return default
        if ans.isdigit() and 1 <= int(ans) <= len(options):
            return int(ans) - 1


# ---------------------------------------------------------------- network

def tcp_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def tcp_rtt_ms(host: str, port: int, timeout: float = 2.0) -> Optional[float]:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return (time.perf_counter() - t0) * 1000
    except OSError:
        return None


def local_ipv4() -> Optional[str]:
    """The address this machine uses for outbound LAN traffic (no packets are sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


class HttpResult:
    def __init__(self, status: int, body: bytes, headers: Dict[str, str]):
        self.status = status
        self.body = body
        self.headers = headers

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def xml(self) -> Optional[ET.Element]:
        if not self.body or not self.body.lstrip().startswith(b"<"):
            return None
        try:
            return ET.fromstring(self.body)
        except ET.ParseError:
            return None


_INSECURE = ssl.create_default_context()
_INSECURE.check_hostname = False
_INSECURE.verify_mode = ssl.CERT_NONE


def http(method: str, url: str, headers: Optional[Dict[str, str]] = None, data: Optional[bytes] = None,
         timeout: float = 30, verify_tls: bool = False) -> HttpResult:
    """HTTP request that never raises for HTTP status codes. Network errors return status 0."""
    h = {"User-Agent": USER_AGENT, "Accept": "application/xml"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    ctx = None if verify_tls else _INSECURE
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return HttpResult(resp.status, resp.read(), dict(resp.headers))
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return HttpResult(e.code, body, dict(e.headers or {}))
    except (urllib.error.URLError, OSError, ValueError) as e:
        return HttpResult(0, str(e).encode(), {})


def tls_cert_names(host: str, port: int, timeout: float = 5) -> Tuple[Optional[str], list]:
    """Return (common name, subjectAltNames) of the server certificate, without verifying it."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with _INSECURE.wrap_socket(sock, server_hostname=None) as tls:
                der = tls.getpeercert(binary_form=True)
    except OSError:
        return None, []
    # Decode just enough of the DER to find DNS names: look for the "*.<hash>.plex.direct" pattern.
    text = der.decode("latin-1") if der else ""
    import re
    names = sorted(set(re.findall(r"\*\.[0-9a-f]{32}\.plex\.direct", text)))
    return (names[0] if names else None), names


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return ("%.0f %s" if unit == "B" else "%.1f %s") % (n, unit)
        n /= 1024.0
    return str(n)
