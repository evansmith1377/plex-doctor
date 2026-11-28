"""Minimal Plex Media Server API client plus the authentication fallback chain."""
from __future__ import annotations

import io
import json
import os
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .util import HttpResult, http, say

CLIENT_ID_FILE = Path.home() / ".plexdoctor" / "client-id"


def client_id() -> str:
    try:
        return CLIENT_ID_FILE.read_text().strip()
    except OSError:
        cid = "plexdoctor-" + uuid.uuid4().hex
        CLIENT_ID_FILE.parent.mkdir(parents=True, exist_ok=True)
        CLIENT_ID_FILE.write_text(cid)
        return cid


class PlexError(Exception):
    pass


class PlexServer:
    def __init__(self, url: str, token: Optional[str] = None, timeout: float = 60):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self._prefs: Optional[Dict[str, ET.Element]] = None
        self._root: Optional[ET.Element] = None

    # ------------------------------------------------------------ transport
    def _headers(self) -> Dict[str, str]:
        h = {"X-Plex-Client-Identifier": client_id(), "X-Plex-Product": "Plex Doctor"}
        if self.token:
            h["X-Plex-Token"] = self.token
        return h

    def request(self, method: str, path: str, params: Optional[Dict[str, object]] = None,
                timeout: Optional[float] = None) -> HttpResult:
        url = self.url + path
        if params:
            url += ("&" if "?" in path else "?") + urllib.parse.urlencode(params)
        return http(method, url, headers=self._headers(), timeout=timeout or self.timeout)

    def get(self, path: str, params: Optional[Dict[str, object]] = None, timeout: Optional[float] = None) -> ET.Element:
        r = self.request("GET", path, params, timeout)
        if r.status != 200:
            raise PlexError("GET %s -> HTTP %s" % (path, r.status))
        root = r.xml()
        if root is None:
            raise PlexError("GET %s returned no XML" % path)
        return root

    def try_get(self, path: str, params: Optional[Dict[str, object]] = None) -> Optional[ET.Element]:
        try:
            return self.get(path, params)
        except PlexError:
            return None

    def put(self, path: str, params: Optional[Dict[str, object]] = None) -> int:
        return self.request("PUT", path, params).status

    def post(self, path: str, params: Optional[Dict[str, object]] = None) -> int:
        return self.request("POST", path, params).status

    # ------------------------------------------------------------ basics
    def is_authorized(self) -> bool:
        return self.request("GET", "/status/sessions", timeout=10).status == 200

    @property
    def root(self) -> ET.Element:
        if self._root is None:
            self._root = self.get("/")
        return self._root

    @property
    def name(self) -> str:
        return self.root.get("friendlyName", "")

    @property
    def version(self) -> str:
        return self.root.get("version", "")

    @property
    def platform(self) -> str:
        return self.root.get("platform", "")

    @property
    def machine_id(self) -> str:
        # Needed before sign-in (to pick this server's token from plex.tv), when '/' still answers 401.
        # /identity answers without a token.
        if self._root is not None:
            return self._root.get("machineIdentifier", "")
        ident = self.request("GET", "/identity", timeout=10).xml()
        return ident.get("machineIdentifier", "") if ident is not None else ""

    @property
    def host(self) -> str:
        return urllib.parse.urlparse(self.url).hostname or ""

    @property
    def port(self) -> int:
        return urllib.parse.urlparse(self.url).port or 32400

    # ------------------------------------------------------------ prefs
    def prefs(self, refresh: bool = False) -> Dict[str, ET.Element]:
        if self._prefs is None or refresh:
            self._prefs = {s.get("id"): s for s in self.get("/:/prefs").iter("Setting")}
        return self._prefs

    def pref(self, key: str, default: str = "") -> str:
        el = self.prefs().get(key)
        return el.get("value", default) if el is not None else default

    def set_prefs(self, _check: bool = True, **values: object) -> bool:
        """Change server settings and read them back. Plex answers 200 even for setting names it doesn't know, so
        success is judged by the read-back. With _check (default) a change that didn't stick raises RuntimeError,
        so a fix can never report success for a setting Plex ignored."""
        unknown = [k for k in values if self.prefs().get(k) is None]
        status = self.put("/:/prefs", {k: v for k, v in values.items()})
        self.prefs(refresh=True)
        bad = [k for k, v in values.items() if self.pref(k) != str(v)]
        if _check and (unknown or bad or status != 200):
            raise RuntimeError("Plex didn't accept the change (%s)" % (
                "unknown setting: %s" % ", ".join(unknown) if unknown else
                "HTTP %s" % status if status != 200 else "still: " + ", ".join(
                    "%s=%r" % (k, self.pref(k)) for k in bad)))
        return status == 200 and not bad

    # ------------------------------------------------------------ library
    def sections(self) -> List[ET.Element]:
        return list(self.get("/library/sections").iter("Directory"))

    def section_items(self, key: str, type_: Optional[int] = None, extra: Optional[Dict[str, object]] = None,
                      page: int = 2000) -> Iterable[ET.Element]:
        start = 0
        while True:
            params: Dict[str, object] = {"X-Plex-Container-Start": start, "X-Plex-Container-Size": page}
            if type_:
                params["type"] = type_
            if extra:
                params.update(extra)
            mc = self.get("/library/sections/%s/all" % key, params, timeout=180)
            items = [c for c in mc if c.tag in ("Video", "Directory", "Track", "Photo")]
            for it in items:
                yield it
            if len(items) < page:
                return
            start += page

    def section_count(self, key: str, type_: Optional[int] = None, extra: Optional[Dict[str, object]] = None) -> int:
        params: Dict[str, object] = {"X-Plex-Container-Start": 0, "X-Plex-Container-Size": 0}
        if type_:
            params["type"] = type_
        if extra:
            params.update(extra)
        return int(self.get("/library/sections/%s/all" % key, params).get("totalSize", "0"))

    def metadata(self, rating_key: str, **params: object) -> Optional[ET.Element]:
        mc = self.try_get("/library/metadata/%s" % rating_key, params or None)
        if mc is None:
            return None
        return next((c for c in mc), None)

    def activities(self) -> List[ET.Element]:
        mc = self.try_get("/activities")
        return [a for a in (mc if mc is not None else []) if a.get("type")]

    def sessions(self) -> List[ET.Element]:
        mc = self.try_get("/status/sessions")
        return list(mc) if mc is not None else []

    def is_idle(self) -> bool:
        return not self.sessions() and not self.activities()

    def wait_for_activities(self, match: str = "", timeout: float = 600) -> None:
        time.sleep(5)
        end = time.time() + timeout
        while time.time() < end:
            if not any(match in (a.get("type") or "") for a in self.activities()):
                return
            time.sleep(5)

    def download_logs(self) -> Dict[str, str]:
        r = self.request("GET", "/diagnostics/logs", timeout=300)
        if r.status != 200 or not r.body.startswith(b"PK"):
            raise PlexError("could not download logs (HTTP %s)" % r.status)
        out = {}
        with zipfile.ZipFile(io.BytesIO(r.body)) as z:
            for n in z.namelist():
                if n.endswith(".log") or ".log." in n:
                    out[n.split("/")[-1]] = z.read(n).decode("utf-8", "replace")
        return out


# ---------------------------------------------------------------- authentication

def local_token() -> Optional[str]:
    """Token of the Plex server running on THIS machine, if any (Windows registry or Preferences.xml)."""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Plex, Inc.\Plex Media Server") as k:
                return winreg.QueryValueEx(k, "PlexOnlineToken")[0] or None
        except OSError:
            return None
    for p in ("/volume1/PlexMediaServer/AppData/Plex Media Server/Preferences.xml",
              "/var/packages/PlexMediaServer/shares/PlexMediaServer/AppData/Plex Media Server/Preferences.xml",
              "/var/lib/plexmediaserver/Library/Application Support/Plex Media Server/Preferences.xml",
              os.path.expanduser("~/Library/Application Support/Plex Media Server/Preferences.xml")):
        try:
            return ET.parse(p).getroot().get("PlexOnlineToken") or None
        except (OSError, ET.ParseError):
            continue
    return None


def pin_login(timeout: float = 300) -> Optional[str]:
    """plex.tv PIN sign-in: the user approves in their own browser; we never see a password."""
    base = {"X-Plex-Client-Identifier": client_id(), "X-Plex-Product": "Plex Doctor", "Accept": "application/json"}
    r = http("POST", "https://plex.tv/api/v2/pins?strong=true", headers=base, data=b"", verify_tls=True)
    if r.status not in (200, 201):
        return None
    pin = json.loads(r.text)
    link = "https://app.plex.tv/auth#?" + urllib.parse.urlencode(
        {"clientID": client_id(), "code": pin["code"], "context[device][product]": "Plex Doctor"})
    say("Open this link and sign in to approve Plex Doctor (it waits up to %d minutes):" % (timeout // 60), "cyan")
    say("  " + link)
    try:
        import webbrowser
        webbrowser.open(link)
    except Exception:
        pass
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(2)
        r = http("GET", "https://plex.tv/api/v2/pins/%s" % pin["id"], headers=base, verify_tls=True)
        if r.status == 200:
            tok = json.loads(r.text).get("authToken")
            if tok:
                return tok
    return None


def server_token_from_account(account_token: str, machine_id: str) -> Optional[str]:
    """Exchange an account token for this server's access token via plex.tv resources."""
    r = http("GET", "https://plex.tv/api/v2/resources?includeHttps=1",
             headers={"X-Plex-Token": account_token, "X-Plex-Client-Identifier": client_id(),
                      "Accept": "application/json"}, verify_tls=True)
    if r.status != 200:
        return None
    for res in json.loads(r.text):
        if res.get("clientIdentifier") == machine_id:
            return res.get("accessToken") or account_token
    return account_token
