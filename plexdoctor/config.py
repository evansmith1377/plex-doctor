"""Manual settings, used when automatic discovery/authentication/host access fails.

Stored as JSON at ~/.plexdoctor/config.json (override with --config or PLEXDOCTOR_CONFIG).
Every key is optional. Example:

{
  "servers": [
    {
      "url": "http://192.168.1.177:32400",
      "token": "xxxxxxxx",                       // optional; see README for how to find it
      "host": {                                  // optional host access for file-level checks
        "type": "smb",                           // "local", "smb" or "ssh"
        "data_dir": "\\\\PLEXPC\\C$\\Users\\<user>\\AppData\\Local\\Plex Media Server"
      }
    },
    {
      "url": "http://192.168.1.171:32400",
      "host": {"type": "ssh", "ssh": "admin@192.168.1.171",
               "data_dir": "/volume1/PlexMediaServer/AppData/Plex Media Server"}
    }
  ],
  "scan_subnets": ["192.168.1.0/24"],          // extra subnets to scan for servers
  "skip_checks": ["clients.ping"],             // check ids to skip
  "trusted_devices": ["192.168.1.201"],        // IPs to offer for the allowedNetworks fix
  "backup_path": "\\\\NAS\\Media\\_backups\\Plex Databases"
}
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_PATH = Path(os.environ.get("PLEXDOCTOR_CONFIG", Path.home() / ".plexdoctor" / "config.json"))


class Config:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self.data: Dict[str, Any] = {}
        if self.path.exists():
            text = self.path.read_text(encoding="utf-8")
            # Allow // comments, as in the example above.
            lines = [ln for ln in text.splitlines() if not ln.strip().startswith("//")]
            self.data = json.loads("\n".join(_strip_trailing_comments(ln) for ln in lines) or "{}")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def server_entry(self, url: str) -> Dict[str, Any]:
        for s in self.data.get("servers", []):
            if s.get("url", "").rstrip("/") == url.rstrip("/"):
                return s
        return {}

    def remember_server(self, url: str, **fields: Any) -> None:
        servers = self.data.setdefault("servers", [])
        entry = self.server_entry(url)
        if not entry:
            entry = {"url": url}
            servers.append(entry)
        entry.update({k: v for k, v in fields.items() if v is not None})


def _strip_trailing_comments(line: str) -> str:
    # Remove "// ..." that is outside a JSON string.
    in_str = False
    esc = False
    for i, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
        elif ch == '"':
            in_str = not in_str
        elif ch == "/" and not in_str and line[i:i + 2] == "//":
            return line[:i]
    return line
