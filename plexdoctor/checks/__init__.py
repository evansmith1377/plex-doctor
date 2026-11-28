"""Check framework.

A check is a function decorated with @check(...). It receives a Context and returns Findings.
A Finding may carry a Fix. Fix risk levels:
  safe    - reversible setting change with no data impact; may run automatically with --auto-fix safe
  confirm - changes data or behaviour in a way the user should approve (always prompts)
  manual  - Plex Doctor can't do it; the fix explains the steps
"""
from __future__ import annotations

import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..config import Config
from ..hostaccess import HostAccess
from ..logs import PlexLogs
from ..plex import PlexServer

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2, "ok": 3}


@dataclass
class Fix:
    summary: str
    risk: str = "confirm"                                  # safe | confirm | manual
    apply: Optional[Callable[["Context"], str]] = None     # returns a short result message
    manual_steps: str = ""


@dataclass
class Finding:
    check_id: str
    severity: str
    title: str
    detail: str = ""
    evidence: List[str] = field(default_factory=list)
    fix: Optional[Fix] = None
    category: str = ""
    fix_result: str = ""


@dataclass
class CheckDef:
    id: str
    category: str
    title: str
    func: Callable[["Context"], List[Finding]]
    deep_only: bool = False
    needs_logs: bool = False


REGISTRY: List[CheckDef] = []


def check(id: str, category: str, title: str, deep_only: bool = False, needs_logs: bool = False):
    def deco(func):
        REGISTRY.append(CheckDef(id, category, title, func, deep_only, needs_logs))
        return func
    return deco


class Context:
    def __init__(self, server: PlexServer, config: Config, host: Optional[HostAccess] = None,
                 deep: bool = False, log=print):
        self.server = server
        self.config = config
        self.host = host
        self.deep = deep
        self.log = log
        self.cache: Dict[str, Any] = {}

    @property
    def logs(self) -> Optional[PlexLogs]:
        if "logs" not in self.cache:
            try:
                self.cache["logs"] = PlexLogs(self.server.download_logs())
            except Exception as e:  # logs are optional; checks degrade gracefully
                self.log("  (could not download server logs: %s)" % e)
                self.cache["logs"] = None
        return self.cache["logs"]

    @property
    def sections(self):
        if "sections" not in self.cache:
            self.cache["sections"] = self.server.sections()
        return self.cache["sections"]

    @property
    def players(self):
        if "players" not in self.cache:
            from ..discovery import gdm_search, roku_search
            _servers, gdm_players = gdm_search(timeout=2)
            rokus = roku_search()
            seen = {p.address for p in rokus}
            self.cache["players"] = rokus + [p for p in gdm_players if p.address not in seen]
        return self.cache["players"]

    @property
    def is_windows(self) -> bool:
        return self.server.platform.lower().startswith("windows")

    @property
    def is_synology(self) -> bool:
        hw = (self.logs.hardware() if self.logs else "") + " " + self.server.root.get("platformVersion", "")
        return "synology" in hw.lower() or (self.host is not None and "/volume" in self.host.data_dir)


def run_checks(ctx: Context, only: Optional[List[str]] = None, skip: Optional[List[str]] = None,
               progress: Optional[Callable[[CheckDef], None]] = None) -> List[Finding]:
    from . import (clients, library, logs_health, media, network, repairs, security, server_settings, storage)  # noqa: F401
    findings: List[Finding] = []
    skip = set(skip or []) | set(ctx.config.get("skip_checks", []))
    for c in REGISTRY:
        if only and not any(c.id == o or c.id.startswith(o + ".") or c.category == o for o in only):
            continue
        if c.id in skip or (c.deep_only and not ctx.deep):
            continue
        if progress:
            progress(c)
        try:
            for f in c.func(ctx) or []:
                f.category = f.category or c.category
                findings.append(f)
        except Exception as e:
            findings.append(Finding(c.id, "info", "Check could not complete: %s" % c.title,
                                    "%s: %s" % (type(e).__name__, e),
                                    evidence=traceback.format_exc().splitlines()[-3:], category=c.category))
    findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.category, f.check_id))
    return findings
