"""Parse Plex Media Server logs downloaded through /diagnostics/logs."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

LINE_RE = re.compile(r"^(?P<ts>\w{3} \d{2}, \d{4} \d{2}:\d{2}:\d{2}\.\d{3}) \[(?P<tid>\d+)\] (?P<level>[A-Z]+) - (?P<msg>.*)$")
REQ_RE = re.compile(r"Request: \[(?P<ip>[0-9a-fA-F.:]+?):\d+ \((?P<net>[^)]*)\)\] (?P<method>[A-Z]+) (?P<path>\S+)"
                    r".*?(?P<auth>Signed-in Token \((?P<user>[^)]*)\)|Signed-in|Unauthenticated)?$")
DONE_RE = re.compile(r"Completed: \[(?P<ip>[0-9a-fA-F.:]+?):\d+\] (?P<status>\d{3}) (?P<method>[A-Z]+) (?P<path>\S+)")
START_RE = re.compile(r"Plex Media Server v(?P<ver>\S+) - (?P<hw>.*?) - build: (?P<build>\S+)")


@dataclass
class LogLine:
    ts: datetime
    level: str
    msg: str
    file: str


@dataclass
class Request:
    ts: datetime
    ip: str
    net: str
    method: str
    path: str
    user: str
    status: Optional[int] = None


def _parse_ts(s: str) -> Optional[datetime]:
    try:
        return datetime.strptime(s, "%b %d, %Y %H:%M:%S.%f")
    except ValueError:
        return None


class PlexLogs:
    def __init__(self, files: Dict[str, str]):
        self.files = files
        self.lines: List[LogLine] = []
        for name in sorted(n for n in files if n.startswith("Plex Media Server") and n.endswith(".log")):
            for raw in files[name].splitlines():
                m = LINE_RE.match(raw)
                if not m:
                    continue
                ts = _parse_ts(m.group("ts"))
                if ts:
                    self.lines.append(LogLine(ts, m.group("level"), m.group("msg"), name))
        self.lines.sort(key=lambda l: l.ts)
        self._requests: Optional[List[Request]] = None

    # ------------------------------------------------------------ basics
    @property
    def span(self) -> Tuple[Optional[datetime], Optional[datetime]]:
        if not self.lines:
            return None, None
        return self.lines[0].ts, self.lines[-1].ts

    def grep(self, pattern: str, level: Optional[str] = None) -> List[LogLine]:
        rx = re.compile(pattern)
        return [l for l in self.lines if (level is None or l.level == level) and rx.search(l.msg)]

    def count(self, pattern: str, level: Optional[str] = None) -> int:
        return len(self.grep(pattern, level))

    def debug_enabled(self) -> bool:
        """Is Plex writing DEBUG lines now? Only lines since the latest start count: debug output from before a
        restart stays in the rotated logs for hours and says nothing about the current setting."""
        starts = self.starts()
        recent = [l for l in self.lines if l.ts >= starts[-1][0]] if starts else self.lines
        return any(l.level == "DEBUG" for l in recent[-5000:])

    # ------------------------------------------------------------ server lifecycle
    def starts(self) -> List[Tuple[datetime, str, str]]:
        """Real server starts. Every rotated log file also begins with the same version banner, so a banner only
        counts as a start when startup work follows it (database migrations, path watching, WAL recovery)."""
        out = []
        for i, l in enumerate(self.lines):
            m = START_RE.search(l.msg)
            if not m:
                continue
            window = self.lines[i + 1:i + 60]
            if any(("Running migrations" in w.msg or "Refreshing paths watched" in w.msg or "recovered" in w.msg
                    or "Opening 20 database sessions" in w.msg) and (w.ts - l.ts).total_seconds() < 120 for w in window):
                out.append((l.ts, m.group("ver"), m.group("hw")))
        return out

    def banner_hardware(self) -> str:
        for l in reversed(self.lines):
            m = START_RE.search(l.msg)
            if m:
                return m.group("hw")
        return ""

    def hardware(self) -> str:
        return self.banner_hardware()

    def clean_exit_times(self) -> List[datetime]:
        """Times the Crash Uploader recorded an orderly shutdown ('Session Health - Status: exited')."""
        out = []
        for name, text in self.files.items():
            if not name.startswith("Plex Crash Uploader"):
                continue
            for m in re.finditer(r"^(\w{3} \d{2}, \d{4} \d{2}:\d{2}:\d{2}\.\d{3}).*Session Health - Status: exited", text, re.M):
                ts = _parse_ts(m.group(1))
                if ts:
                    out.append(ts)
        return sorted(out)

    def unclean_stops(self) -> List[Tuple[datetime, Optional[LogLine]]]:
        """Server starts that were NOT preceded by an orderly shutdown (crash, forced kill, power loss/OS reboot).

        Orderly shutdowns leave a Crash Uploader 'Session Health - Status: exited' record and/or end the log with
        'Killing Plex Transcoder/Scanner process' lines. (The Crash Uploader also runs at every startup, so its
        'minidump directory' lines alone do NOT indicate a crash.)
        """
        exits = self.clean_exit_times()
        oldest_uploader = min((_parse_ts(re.search(r"^(\w{3} \d{2}, \d{4} \d{2}:\d{2}:\d{2}\.\d{3})", t, re.M).group(1))
                               for n, t in self.files.items()
                               if n.startswith("Plex Crash Uploader") and re.search(r"^\w{3} \d{2}, \d{4}", t, re.M)),
                              default=None)
        out = []
        starts = [s[0] for s in self.starts()]
        for i, st in enumerate(starts):
            if i == 0 and not any(l.ts < st for l in self.lines):
                continue  # first start in the logs: nothing before it to judge
            before = self.last_lines_before(st, 6)
            last = before[-1] if before else None
            killed = any("Killing Plex" in l.msg or "Shutting down" in l.msg for l in before)
            recent_exit = last is not None and any(last.ts.timestamp() - 120 <= e.timestamp() <= st.timestamp() for e in exits)
            # The uploader runs a few seconds after each start, so its records "cover" a start up to 5 minutes later.
            covered = oldest_uploader is not None and oldest_uploader.timestamp() <= st.timestamp() + 300
            if killed or recent_exit:
                continue
            if not covered:
                continue  # no Crash Uploader records reach back this far: can't tell clean from unclean
            if last is not None and (st - last.ts).total_seconds() > 6 * 3600:
                continue  # long silence before the start: server was off (shut down/powered off), not a crash loop
            out.append((st, last))
        return out

    def last_lines_before(self, ts: datetime, n: int = 5) -> List[LogLine]:
        before = [l for l in self.lines if l.ts < ts]
        return before[-n:]

    # ------------------------------------------------------------ requests
    def requests(self) -> List[Request]:
        if self._requests is None:
            reqs: List[Request] = []
            pending: Dict[str, Request] = {}
            for l in self.lines:
                m = REQ_RE.search(l.msg)
                if m:
                    r = Request(l.ts, m.group("ip"), m.group("net"), m.group("method"), m.group("path"),
                                m.group("user") or ("" if not m.group("auth") else m.group("auth")))
                    reqs.append(r)
                    pending[r.method + r.path] = r
                    continue
                d = DONE_RE.search(l.msg)
                if d:
                    r = pending.pop(d.group("method") + d.group("path"), None)
                    if r:
                        r.status = int(d.group("status"))
            self._requests = reqs
        return self._requests

    def write_requests(self) -> List[Request]:
        return [r for r in self.requests() if r.method in ("PUT", "POST", "DELETE")]

    # ------------------------------------------------------------ helpers for checks
    def normalized_counts(self, level: str, top: int = 40) -> List[Tuple[int, str]]:
        c: Counter = Counter()
        for l in self.lines:
            if l.level == level:
                c[normalize(l.msg)] += 1
        return [(n, m) for m, n in c.most_common(top)]

    def failing_files(self) -> Dict[str, Counter]:
        """Media files Plex repeatedly fails to analyze/transcode, with the failure kinds."""
        out: Dict[str, Counter] = defaultdict(Counter)
        for l in self.lines:
            m = re.search(r"Failed to (transcode file \(-?\d+\)|get a decision for): (.+)$", l.msg)
            if m:
                out[m.group(2).strip()][m.group(1)] += 1
        return out

    def failing_loudness_items(self) -> Counter:
        c: Counter = Counter()
        for l in self.grep(r"LoudnessJobManager: job for item \d+ failed"):
            c[re.search(r"item (\d+)", l.msg).group(1)] += 1
        return c

    def storms(self, pattern: str = "Held transaction for too long", per_minutes: int = 60,
               threshold: int = 1000) -> List[Tuple[datetime, int]]:
        """Hours in which a warning occurs more than `threshold` times."""
        buckets: Counter = Counter()
        for l in self.grep(pattern):
            buckets[l.ts.replace(minute=0, second=0, microsecond=0)] += 1
        return sorted((t, n) for t, n in buckets.items() if n >= threshold)

    def requests_between(self, start: datetime, end: datetime) -> List[Request]:
        return [r for r in self.requests() if start <= r.ts < end]


def normalize(msg: str) -> str:
    msg = re.sub(r"\[Req#[0-9a-f]+[^\]]*\]", "", msg)
    msg = re.sub(r'"[^"]*"', '"…"', msg)
    msg = re.sub(r"\\\\[^ ]+", "PATH", msg)
    msg = re.sub(r"[0-9a-f]{8,}", "X", msg)
    msg = re.sub(r"\d+(\.\d+)?", "N", msg)
    return msg.strip()[:140]
