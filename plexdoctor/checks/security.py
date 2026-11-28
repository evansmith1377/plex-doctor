"""Security: unauthenticated access, internet probes, exposed services."""
from __future__ import annotations

import ipaddress
from typing import List

from . import Context, Finding, Fix, check
from ..util import ask_text, local_ipv4, say


def _parse_networks(value: str) -> List[ipaddress.IPv4Network]:
    nets = []
    for part in [p.strip() for p in value.replace(";", ",").split(",") if p.strip()]:
        try:
            if "/" in part:
                addr, mask = part.split("/", 1)
                nets.append(ipaddress.ip_network("%s/%s" % (addr, mask), strict=False))
            else:
                nets.append(ipaddress.ip_network(part + "/32"))
        except ValueError:
            continue
    return nets


def broad_networks(value: str, max_hosts: int = 16) -> List[str]:
    """Entries in allowedNetworks that cover more than `max_hosts` addresses."""
    return [str(n) for n in _parse_networks(value) if n.num_addresses > max_hosts]


@check("security.allowed_networks", "Security", "Devices allowed without signing in")
def allowed_networks(ctx: Context) -> List[Finding]:
    value = ctx.server.pref("allowedNetworks")
    if not value.strip():
        return [Finding("security.allowed_networks", "ok", "Every device must sign in (no unauthenticated networks)")]
    broad = broad_networks(value)
    if not broad:
        return [Finding("security.allowed_networks", "ok", "Unauthenticated access is limited to specific devices",
                        evidence=[value])]

    def apply(c: Context) -> str:
        proposal = []
        for ip in [c.server.host, local_ipv4()] + list(c.config.get("trusted_devices", [])):
            if ip and ip not in proposal:
                proposal.append(ip)
        players = c.players
        say("\nDevices found on the network that use Plex:")
        for p in players:
            say("  %-15s %s (%s)" % (p.address, p.name, p.product))
            if p.address not in proposal:
                proposal.append(p.address)
        say("Anything signed in to Plex (apps, TVs, Rokus) keeps working without being listed here; the list only "
            "controls who gets admin access *without* signing in.")
        text = ask_text("Allowed IPs (comma separated, empty = everyone must sign in)", ",".join(proposal))
        c.server.set_prefs(allowedNetworks=text)
        return "allowedNetworks is now %r" % c.server.pref("allowedNetworks")

    return [Finding("security.allowed_networks", "warning", "Whole networks can control Plex without signing in",
                    "allowedNetworks gives full admin access (change settings, delete libraries, read logs) to every "
                    "device in: %s. That includes guests, IoT devices and cameras. Signed-in apps don't need this." %
                    ", ".join(broad),
                    evidence=[value],
                    fix=Fix("Replace with a short list of trusted device IPs (or clear it)", "confirm", apply))]


@check("security.internet_probes", "Security", "Requests from the internet that tried to change things", needs_logs=True)
def internet_probes(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    hits = []
    for r in ctx.logs.write_requests():
        try:
            ip = ipaddress.ip_address(r.ip)
        except ValueError:
            continue
        if ip.is_global:
            hits.append(r)
    if not hits:
        return []
    succeeded = [r for r in hits if r.status and r.status < 400 and not r.user]
    sev = "critical" if succeeded else "info"
    title = ("Unauthenticated changes from the internet SUCCEEDED" if succeeded
             else "Internet hosts tried to change server settings (blocked)")
    detail = ("Plex rejected these (401/403). This is automated scanning of servers with remote access on; "
              "keep Plex updated and allowedNetworks tight." if not succeeded else
              "These requests were accepted without a token. Turn off remote access, restrict allowedNetworks, update "
              "Plex, and review settings (especially Transcoder options) for injected values.")
    ev = ["%s %s %s %s -> %s" % (r.ts.strftime("%Y-%m-%d %H:%M"), r.ip, r.method, r.path[:120], r.status) for r in hits[:15]]
    return [Finding("security.internet_probes", sev, title, detail, evidence=ev)]


@check("security.transcoder_injection", "Security", "Suspicious values in transcoder options")
def transcoder_injection(ctx: Context) -> List[Finding]:
    bad = []
    for key in ("TranscoderH264Options", "TranscoderH264OptionsOverride"):
        v = ctx.server.pref(key)
        if v and any(s in v for s in ("dump", "/", "\\", "..")):
            bad.append("%s = %r" % (key, v))
    if not bad:
        return []

    def apply(c: Context) -> str:
        c.server.set_prefs(TranscoderH264Options="", TranscoderH264OptionsOverride="")
        return "transcoder option overrides cleared"

    return [Finding("security.transcoder_injection", "critical", "Transcoder options contain file-writing parameters",
                    "Attackers abuse these to write files on the server. Clear them and check the server for compromise.",
                    evidence=bad, fix=Fix("Clear the transcoder option overrides", "safe", apply))]


@check("security.dlna", "Security", "DLNA server")
def dlna(ctx: Context) -> List[Finding]:
    if ctx.server.pref("DlnaEnabled") == "1":
        return [Finding("security.dlna", "info", "DLNA is on",
                        "DLNA serves your libraries to any device on the LAN with no sign-in or parental controls.",
                        fix=Fix("Turn off DLNA (Settings > DLNA)", "confirm",
                                lambda c: c.server.set_prefs(DlnaEnabled=0) and "DLNA turned off"))]
    return []
