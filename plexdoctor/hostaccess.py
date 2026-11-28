"""Optional file-level access to the Plex server's data folder.

* local - Plex Doctor is running on the Plex server itself (auto-detected)
* smb   - a network path to the data folder, e.g. \\\\SERVER\\C$\\Users\\me\\AppData\\Local\\Plex Media Server
* ssh   - a Synology/Linux server reached with the system `ssh` client (key-based login recommended)

Only a handful of operations are needed, so each backend implements the same small interface.
"""
from __future__ import annotations

import os
import posixpath
import shlex
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

WINDOWS_DEFAULT = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Plex Media Server")
LINUX_CANDIDATES = [
    "/volume1/PlexMediaServer/AppData/Plex Media Server",                       # Synology DSM 7
    "/var/packages/PlexMediaServer/shares/PlexMediaServer/AppData/Plex Media Server",
    "/volume1/Plex/Library/Application Support/Plex Media Server",              # Synology DSM 6
    "/var/lib/plexmediaserver/Library/Application Support/Plex Media Server",   # Debian/Ubuntu packages
]


class HostAccess:
    kind = "none"
    data_dir = ""
    sep = os.sep

    def join(self, *parts: str) -> str:
        return os.path.join(self.data_dir, *parts)

    # The interface. Paths are absolute on the target host.
    def exists(self, path: str) -> bool: raise NotImplementedError
    def listdir(self, path: str) -> List[str]: raise NotImplementedError
    def file_size(self, path: str) -> Optional[int]: raise NotImplementedError
    def tree_size(self, path: str) -> int: raise NotImplementedError
    def rename(self, src: str, dst: str) -> None: raise NotImplementedError
    def read_text(self, path: str) -> Optional[str]: raise NotImplementedError
    def run(self, command: str) -> Tuple[int, str]: return 1, "not supported"
    def disk_free(self, path: str) -> Optional[Tuple[int, int]]: return None

    def describe(self) -> str:
        return "%s: %s" % (self.kind, self.data_dir)


class LocalHost(HostAccess):
    """Local filesystem or a UNC/SMB path (both are ordinary paths to Python on Windows)."""

    def __init__(self, data_dir: str, kind: str = "local"):
        self.data_dir = data_dir
        self.kind = kind

    def _long(self, path: str) -> str:
        # Bypass MAX_PATH on Windows so overly long paths can still be inspected and renamed.
        if os.name == "nt" and not path.startswith("\\\\?\\"):
            return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + os.path.abspath(path)
        return path

    def exists(self, path: str) -> bool:
        return os.path.exists(self._long(path))

    def listdir(self, path: str) -> List[str]:
        try:
            return sorted(os.listdir(self._long(path)))
        except OSError:
            return []

    def file_size(self, path: str) -> Optional[int]:
        try:
            return os.path.getsize(self._long(path))
        except OSError:
            return None

    def tree_size(self, path: str) -> int:
        total = 0
        for root, _dirs, files in os.walk(self._long(path)):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total

    def rename(self, src: str, dst: str) -> None:
        os.rename(self._long(src), self._long(dst))

    def read_text(self, path: str) -> Optional[str]:
        try:
            return Path(self._long(path)).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def disk_free(self, path: str) -> Optional[Tuple[int, int]]:
        import shutil
        try:
            u = shutil.disk_usage(self._long(path))
            return u.free, u.total
        except OSError:
            return None


class SshHost(HostAccess):
    """Runs simple POSIX commands over ssh (Synology DSM, Linux)."""
    kind = "ssh"
    sep = "/"

    def __init__(self, target: str, data_dir: str = ""):
        self.target = target
        self.data_dir = data_dir

    def join(self, *parts: str) -> str:
        return posixpath.join(self.data_dir, *parts)

    def run(self, command: str) -> Tuple[int, str]:
        try:
            p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", self.target, command],
                               capture_output=True, text=True, timeout=600)
            return p.returncode, (p.stdout + p.stderr)
        except (OSError, subprocess.TimeoutExpired) as e:
            return 255, str(e)

    def exists(self, path: str) -> bool:
        return self.run("test -e %s" % shlex.quote(path))[0] == 0

    def listdir(self, path: str) -> List[str]:
        rc, out = self.run("ls -1A %s" % shlex.quote(path))
        return sorted(l for l in out.splitlines() if l) if rc == 0 else []

    def file_size(self, path: str) -> Optional[int]:
        rc, out = self.run("stat -c %%s %s" % shlex.quote(path))
        return int(out.strip()) if rc == 0 and out.strip().isdigit() else None

    def tree_size(self, path: str) -> int:
        rc, out = self.run("du -sb %s 2>/dev/null | cut -f1" % shlex.quote(path))
        return int(out.strip()) if rc == 0 and out.strip().isdigit() else 0

    def rename(self, src: str, dst: str) -> None:
        rc, out = self.run("mv %s %s" % (shlex.quote(src), shlex.quote(dst)))
        if rc != 0:
            raise OSError(out)

    def read_text(self, path: str) -> Optional[str]:
        rc, out = self.run("cat %s" % shlex.quote(path))
        return out if rc == 0 else None

    def disk_free(self, path: str) -> Optional[Tuple[int, int]]:
        rc, out = self.run("df -B1 %s | tail -1" % shlex.quote(path))
        parts = out.split()
        if rc == 0 and len(parts) >= 4 and parts[1].isdigit() and parts[3].isdigit():
            return int(parts[3]), int(parts[1])
        return None

    def describe(self) -> str:
        return "ssh %s: %s" % (self.target, self.data_dir)


def detect(server_machine_id: str, settings: Optional[Dict] = None,
           local_app_data_pref: str = "") -> Optional[HostAccess]:
    """Pick host access: manual settings first, then 'am I running on the server?'."""
    settings = settings or {}
    kind = settings.get("type")
    if kind == "ssh" and settings.get("ssh"):
        h = SshHost(settings["ssh"], settings.get("data_dir", ""))
        if not h.data_dir:
            for c in LINUX_CANDIDATES:
                if h.exists(posixpath.join(c, "Preferences.xml")):
                    h.data_dir = c
                    break
        return h if h.data_dir and h.exists(h.data_dir) else None
    if kind in ("smb", "local") and settings.get("data_dir"):
        h = LocalHost(settings["data_dir"], kind)
        return h if h.exists(h.data_dir) else None

    # Automatic: is this machine the server? Compare machine identifiers in Preferences.xml.
    candidates = []
    if local_app_data_pref:
        candidates.append(os.path.join(local_app_data_pref, "Plex Media Server"))
    if os.name == "nt":
        candidates.append(WINDOWS_DEFAULT)
    candidates += LINUX_CANDIDATES
    for c in candidates:
        prefs = os.path.join(c, "Preferences.xml")
        try:
            text = Path(prefs).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if server_machine_id and server_machine_id in text:
            return LocalHost(c, "local")
    return None
