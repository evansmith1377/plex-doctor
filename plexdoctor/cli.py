"""Command line. Running with no arguments starts the guided wizard."""
from __future__ import annotations

import argparse
import os
import sys
import time
import webbrowser
from pathlib import Path
from typing import List, Optional

from . import __version__
from .checks import Context, Finding, run_checks
from .config import Config
from .discovery import discover_servers, gdm_search
from .players import find_players
from .hostaccess import detect as detect_host
from .plex import PlexServer, local_token, pin_login, server_token_from_account
from .report import print_summary, to_html, to_json
from .util import INTERACTIVE, ask_choice, ask_text, ask_yes_no, color, say


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="plexdoctor", description="Find Plex servers, diagnose problems and fix them.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--config", help="path to config file (default ~/.plexdoctor/config.json)")
    p.add_argument("--server", help="server URL, e.g. http://192.168.1.10:32400 (skips discovery)")
    p.add_argument("--token", help="Plex token (skips automatic sign-in)")
    p.add_argument("--host-dir", help="path to the server's 'Plex Media Server' data folder (local or \\\\server\\share)")
    p.add_argument("--ssh", help="user@host for SSH host access (Synology/Linux servers)")
    p.add_argument("--no-update", action="store_true", help="don't check GitHub for a newer version at start")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("discover", help="list Plex servers and players on the network")
    for name, hlp in (("check", "run checks and write a report (no changes)"),
                      ("fix", "run checks, then offer fixes")):
        c = sub.add_parser(name, help=hlp)
        c.add_argument("--deep", action="store_true", help="slower checks: throughput test, ffprobe file diagnosis")
        c.add_argument("--only", nargs="*", help="check ids, id prefixes or categories to run")
        c.add_argument("--skip", nargs="*", help="check ids to skip")
        c.add_argument("--report", help="HTML report path (default: plexdoctor-report-<server>.html)")
        c.add_argument("--json", help="also write findings as JSON")
        c.add_argument("--no-open", action="store_true", help="don't open the report in a browser")
        if name == "fix":
            c.add_argument("--auto-fix", choices=["safe", "none"], default="none",
                           help="'safe' applies low-risk fixes without asking")
            c.add_argument("--yes", action="store_true", help="answer yes to every fix prompt (careful)")
    d = sub.add_parser("diagnose", help="turn on debug logging for a while, then analyze (for intermittent problems)")
    d.add_argument("--minutes", type=int, default=30)
    return p


# ---------------------------------------------------------------- connection

def choose_server(args, cfg: Config) -> Optional[PlexServer]:
    if args.server:
        url = args.server
    else:
        say("Looking for Plex Media Servers (GDM broadcast, then network scan)...", "cyan")
        manual = [s["url"] for s in cfg.get("servers", []) if s.get("url")]
        found = discover_servers(cfg.get("scan_subnets", []), manual)
        if not found:
            say("No servers found automatically.", "yellow")
            url = ask_text("Server URL (e.g. http://192.168.1.10:32400)")
            if not url:
                return None
        else:
            labels = ["%s  %s  v%s  (%s)" % (s.name or "?", s.url, s.version, "+".join(s.sources)) for s in found]
            url = found[ask_choice("Which server?", labels)].url
    return connect(url, args, cfg)


def connect(url: str, args, cfg: Config) -> Optional[PlexServer]:
    entry = cfg.server_entry(url)
    srv = PlexServer(url, args.token or os.environ.get("PLEX_TOKEN") or entry.get("token"))
    if srv.is_authorized():
        how = "token" if srv.token else "allowed network (no sign-in needed)"
        say("Connected to %s (%s) via %s" % (srv.name, srv.url, how), "green")
        return srv
    tok = local_token()
    if tok:
        srv.token = tok
        if srv.is_authorized():
            say("Connected using the token of the Plex server on this machine", "green")
            return srv
    if not INTERACTIVE:
        say("Not authorized. Pass --token or set PLEX_TOKEN.", "red")
        return None
    say("This server needs you to sign in.", "yellow")
    choice = ask_choice("How?", ["Sign in with plex.tv in your browser (recommended)", "Paste a token", "Cancel"])
    if choice == 0:
        acct = pin_login()
        if acct:
            srv.token = server_token_from_account(acct, srv.machine_id or "") or acct
    elif choice == 1:
        srv.token = ask_text("Token")
    if srv.token and srv.is_authorized():
        say("Connected to %s (%s)" % (srv.name, srv.url), "green")
        if ask_yes_no("Save this token in %s for next time?" % cfg.path, True):
            cfg.remember_server(url, token=srv.token)
            cfg.save()
        return srv
    if choice == 0 and srv.token:
        say("Signed in, but that Plex account has no access to this server. Sign in with the server owner's "
            "account (or one the server is shared with), or paste a token.", "red")
    else:
        say("Still not authorized.", "red")
    return None


def host_for(srv: PlexServer, args, cfg: Config):
    settings = dict(cfg.server_entry(srv.url).get("host", {}))
    if args.ssh:
        settings = {"type": "ssh", "ssh": args.ssh, "data_dir": args.host_dir or ""}
    elif args.host_dir:
        settings = {"type": "smb" if args.host_dir.startswith("\\\\") else "local", "data_dir": args.host_dir}
    try:
        app_data = srv.pref("LocalAppDataPath")
    except Exception:
        app_data = ""
    h = detect_host(srv.machine_id, settings, app_data)
    if h:
        say("Host access: %s" % h.describe(), "green")
    else:
        say("No host access (file-level checks skipped). Run on the server or use --host-dir/--ssh for more.", "grey")
    return h


# ---------------------------------------------------------------- commands

def cmd_discover(cfg: Config) -> int:
    say("Plex Media Servers:", "bold")
    for s in discover_servers(cfg.get("scan_subnets", [])):
        say("  %-28s %-24s v%s  [%s]" % (s.name or "?", s.url, s.version, "+".join(s.sources)))
    say("Players (TVs, streaming devices, Plex apps):", "bold")
    _, gdm_players = gdm_search()
    for p in find_players(gdm_players):
        net = p.extra.get("network_type", "")
        if net == "wifi" and p.extra.get("signal_dbm"):
            net += " %s dBm" % p.extra["signal_dbm"]
        say("  %-15s %-26s %-34s %s" % (p.address, p.name[:26], p.product[:34], ("[%s]" % net) if net else "[network: unknown]"))
    return 0


def run_and_report(srv: PlexServer, cfg: Config, args, fix_mode: bool) -> int:
    host = host_for(srv, args, cfg)
    ctx = Context(srv, cfg, host, deep=getattr(args, "deep", False), log=lambda m: say(m, "grey"))
    say("Running checks...", "cyan")
    findings = run_checks(ctx, getattr(args, "only", None), getattr(args, "skip", None),
                          progress=lambda c: say("  %s" % c.title, "grey"))
    print_summary(findings)
    if fix_mode:
        apply_fixes(ctx, findings, args)
    info = {"Server": srv.name, "URL": srv.url, "Version": srv.version, "Platform": "%s %s" % (srv.platform,
            srv.root.get("platformVersion", "")), "Host access": host.describe() if host else "none"}
    safe_name = "".join(ch for ch in (srv.name or "server") if ch.isalnum() or ch in "-_")
    path = Path(getattr(args, "report", None) or "plexdoctor-report-%s.html" % safe_name)
    path.write_text(to_html(findings, info), encoding="utf-8")
    if getattr(args, "json", None):
        Path(args.json).write_text(to_json(findings, info), encoding="utf-8")
    say("\nReport: %s" % path.resolve(), "bold")
    if INTERACTIVE and not getattr(args, "no_open", False):
        webbrowser.open(path.resolve().as_uri())
    return 2 if any(f.severity == "critical" for f in findings) else (1 if any(f.severity == "warning" for f in findings) else 0)


def apply_fixes(ctx: Context, findings: List[Finding], args) -> None:
    fixable = [f for f in findings if f.fix and f.fix.apply and f.severity != "ok"]
    manual = [f for f in findings if f.fix and not f.fix.apply and f.severity in ("critical", "warning")]
    if not fixable and not manual:
        say("\nNothing to fix automatically.", "green")
        return
    say("\nFixes", "bold")
    for f in fixable:
        auto = args.auto_fix == "safe" and f.fix.risk == "safe"
        say("\n%s\n  -> %s  (%s)" % (f.title, f.fix.summary, f.fix.risk), "cyan")
        if auto or getattr(args, "yes", False) or ask_yes_no("  Apply this fix?", False):
            try:
                result = f.fix.apply(ctx)
                if result is False:
                    raise RuntimeError("the change didn't take effect")
                f.fix_result = str(result) if result is not None else "applied (could not verify)"
                say("  done: %s" % f.fix_result, "green")
            except Exception as e:
                f.fix_result = "failed: %s" % e
                say("  failed: %s" % e, "red")
        else:
            f.fix_result = "skipped"
    if manual:
        say("\nThese need you to act:", "bold")
        for f in manual:
            say("  - %s: %s" % (f.title, f.fix.summary))


def cmd_diagnose(srv: PlexServer, cfg: Config, args) -> int:
    was = srv.pref("logDebug")
    if was != "1":
        srv.set_prefs(logDebug=1)  # raises if Plex refuses
        say("Debug logging ON for %d minutes. Reproduce the problem now (e.g. play the file that buffers)." % args.minutes, "yellow")
    try:
        end = time.time() + args.minutes * 60
        while time.time() < end:
            left = int((end - time.time()) / 60)
            print("\r  %d min left (Ctrl+C to stop early)   " % left, end="", flush=True)
            time.sleep(15)
    except KeyboardInterrupt:
        pass
    finally:
        print()
        if was != "1":
            srv.set_prefs(False, logDebug=0)
            say("Debug logging restored to OFF.", "green")
    args.deep, args.only, args.skip, args.report, args.json, args.no_open = False, None, None, None, None, False
    return run_and_report(srv, cfg, args, fix_mode=False)


def main(argv: Optional[List[str]] = None) -> int:
    # Media names often contain characters a legacy console code page can't show (e.g. U+2010 hyphens); never crash on them.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    cfg = Config(Path(args.config) if args.config else None)
    if argv is None:  # real command-line runs only, not tests/embedding
        from .update import auto_update
        auto_update(cfg, args.no_update)
    if args.cmd == "discover":
        return cmd_discover(cfg)
    srv = choose_server(args, cfg)
    if srv is None:
        return 3
    if args.cmd == "check":
        return run_and_report(srv, cfg, args, fix_mode=False)
    if args.cmd == "diagnose":
        return cmd_diagnose(srv, cfg, args)
    if args.cmd is None:  # wizard: check, then offer fixes interactively
        args.deep = ask_yes_no("Run the slower deep checks too (throughput test, file diagnosis)?", False)
        args.auto_fix, args.yes, args.only, args.skip, args.report, args.json, args.no_open = "none", False, None, None, None, None, False
    return run_and_report(srv, cfg, args, fix_mode=True)
