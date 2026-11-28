"""Network: remote access, custom URLs, plex.direct DNS, relay, LAN classification, throughput."""
from __future__ import annotations

import ipaddress
import socket
import time
import urllib.parse
from typing import List

from . import Context, Finding, Fix, check
from ..util import http, human_bytes, local_ipv4, tls_cert_names


@check("network.remote_access", "Network", "Remote access reachability")
def remote_access(ctx: Context) -> List[Finding]:
    acct = ctx.server.try_get("/myplex/account")
    if acct is None:
        return [Finding("network.remote_access", "info", "Can't read remote access status (needs owner access)")]
    a = acct.attrib
    if a.get("signInState") != "ok":
        return [Finding("network.remote_access", "warning", "Server is not signed in to plex.tv",
                        "Remote access, sharing and the plex.tv app list won't work until the server is claimed/signed in.",
                        fix=Fix("Sign the server in: Plex Web > Settings > General > Sign in", "manual"))]
    if ctx.server.pref("PublishServerOnPlexOnlineKey", "0") != "1":
        return [Finding("network.remote_access", "ok", "Remote access is turned off (local use only)")]
    state, err, pending = a.get("mappingState"), a.get("mappingError", ""), a.get("reachabilityPending") == "1"
    pub = "%s:%s" % (a.get("publicAddress", "?"), a.get("publicPort", "?"))
    if state == "mapped" and not pending:
        return [Finding("network.remote_access", "ok", "Remote access confirmed by plex.tv (%s)" % pub)]
    if state == "mapped" and pending:
        return [Finding("network.remote_access", "info", "plex.tv hasn't re-confirmed remote access",
                        "The port mapping (%s) is in place but plex.tv's reachability check is pending. Opening "
                        "Settings > Remote Access in Plex Web makes plex.tv re-test from outside." % pub,
                        fix=Fix("Open Plex Web > Settings > (server) > Remote Access to trigger a re-test", "manual"))]
    manual = ctx.server.pref("ManualPortMappingMode") == "1"
    return [Finding("network.remote_access", "warning", "Remote access is not working (%s)" % (state or "unknown"),
                    "Mapping error: %s. %s" % (err or "none reported",
                                               "Manual port %s is set, so check the router forwards TCP %s to this server "
                                               "and that the server's firewall allows inbound connections from the internet."
                                               % (ctx.server.pref("ManualPortMappingPort"), ctx.server.pref("ManualPortMappingPort"))
                                               if manual else
                                               "Automatic (UPnP/NAT-PMP) mapping failed; set a manual port forward on the router and "
                                               "enable 'Manually specify public port'."),
                    fix=Fix("Fix the router port forward / server firewall, then press Retry in Settings > Remote Access",
                            "manual"))]


@check("network.custom_urls", "Network", "Custom server access URLs point at this server")
def custom_urls(ctx: Context) -> List[Finding]:
    raw = ctx.server.pref("customConnections")
    if not raw.strip():
        return []
    bad = []
    for url in [u.strip() for u in raw.split(",") if u.strip()]:
        r = http("GET", url.rstrip("/") + "/identity", timeout=6)
        root = r.xml()
        mid = root.get("machineIdentifier") if root is not None else None
        if mid != ctx.server.machine_id:
            what = "no answer" if r.status == 0 else ("a different Plex server" if mid else
                                                     "HTTP %s from something that isn't Plex" % r.status)
            bad.append((url, what))
    if not bad:
        return [Finding("network.custom_urls", "ok", "Custom access URLs reach this server")]

    def apply(c: Context) -> str:
        keep = [u.strip() for u in raw.split(",") if u.strip() and u.strip() not in {b[0] for b in bad}]
        c.server.set_prefs(customConnections=",".join(keep))
        return "customConnections is now %r" % (",".join(keep) or "(empty)")

    return [Finding("network.custom_urls", "warning", "Custom server URL doesn't reach Plex",
                    "Clients try these addresses when connecting; a wrong one causes slow or failed connections.",
                    evidence=["%s -> %s" % b for b in bad],
                    fix=Fix("Remove the broken URL(s) from Settings > Network > Custom server access URLs", "safe", apply))]


@check("network.plex_direct", "Network", "plex.direct secure connections (DNS rebinding)")
def plex_direct(ctx: Context) -> List[Finding]:
    host = ctx.server.host
    try:
        ipaddress.ip_address(host)
    except ValueError:
        host = socket.gethostbyname(host)
    cn, _ = tls_cert_names(host, ctx.server.port)
    if not cn:
        return [Finding("network.plex_direct", "info", "Server has no plex.direct certificate",
                        "Secure connections fall back to plain HTTP or the relay. Sign the server in to plex.tv to get one.")]
    name = "%s.%s" % (host.replace(".", "-"), cn[2:])
    try:
        resolved = socket.gethostbyname(name)
    except OSError:
        resolved = None
    if resolved != host:
        return [Finding("network.plex_direct", "warning", "Your DNS blocks plex.direct addresses",
                        "%s resolved to %s instead of %s. Routers and Pi-hole/AdGuard 'DNS rebinding protection' do this; "
                        "Plex apps then can't make secure local connections and fall back to the relay (slow, capped) "
                        "or remote-quality limits." % (name, resolved, host),
                        fix=Fix("Whitelist plex.direct in the router's rebinding protection (e.g. 'rebind_domain=plex.direct' "
                                "for dnsmasq/Pi-hole, or the router's DNS rebind exceptions)", "manual"))]
    r = http("GET", "https://%s:%d/identity" % (name, ctx.server.port), timeout=8, verify_tls=True)
    if r.status != 200:
        return [Finding("network.plex_direct", "warning", "Secure (HTTPS) local connection fails",
                        "DNS resolves correctly but HTTPS to %s failed: %s" % (name, r.text[:160]))]
    return [Finding("network.plex_direct", "ok", "Secure local connections work (plex.direct resolves and TLS is valid)")]


@check("network.wan_classified_lan", "Network", "LAN clients treated as remote", needs_logs=True)
def wan_classified(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    lan_as_wan = {}
    for r in ctx.logs.requests():
        try:
            ip = ipaddress.ip_address(r.ip)
        except ValueError:
            continue
        if ip.is_private and r.net == "WAN":
            lan_as_wan[r.ip] = lan_as_wan.get(r.ip, 0) + 1
    if not lan_as_wan:
        return []
    return [Finding("network.wan_classified_lan", "info", "Some LAN devices connect through the public address",
                    "These private addresses reached the server via its public IP (router hairpin), so Plex counts them "
                    "as remote: remote quality limits and bandwidth caps apply. Point those apps/scripts at the server's "
                    "LAN address (%s), or list your subnet in Settings > Network > LAN Networks." % ctx.server.host,
                    evidence=["%s: %d requests" % kv for kv in sorted(lan_as_wan.items(), key=lambda kv: -kv[1])[:10]],
                    fix=Fix("Set LAN Networks to your subnet", "confirm",
                            lambda c: _set_lan_networks(c)) if not ctx.server.pref("LanNetworksBandwidth") else None)]


def _set_lan_networks(ctx: Context) -> str:
    # Settings > Network > "LAN Networks" is stored as LanNetworksBandwidth (there is no 'LanNetworks' pref).
    ip = ctx.server.host
    net = str(ipaddress.ip_network(ip + "/24", strict=False))
    ctx.server.set_prefs(LanNetworksBandwidth=net)
    return "LAN Networks set to %s" % net


@check("network.relay", "Network", "Relay connections")
def relay(ctx: Context) -> List[Finding]:
    rel = [s for s in ctx.server.sessions() if any(p.get("relayed") == "1" for p in s.iter("Player"))]
    if rel:
        return [Finding("network.relay", "warning", "%d stream(s) are going through the Plex relay" % len(rel),
                        "Relayed streams are capped at about 2 Mbps (1 Mbps without Plex Pass) and cause buffering. "
                        "It means direct remote access isn't working for those clients.")]
    return []


@check("network.throughput", "Network", "Server-to-network throughput", deep_only=True)
def throughput(ctx: Context) -> List[Finding]:
    """Stream part of a real media file from the server for ~15 s and measure the rate."""
    part = None
    for sec in ctx.sections:
        if sec.get("type") in ("movie", "show"):
            t = 1 if sec.get("type") == "movie" else 4
            for it in ctx.server.section_items(sec.get("key"), t, {"X-Plex-Container-Size": 20}, page=20):
                p = it.find("Media/Part")
                if p is not None and int(p.get("size", "0")) > 300_000_000:
                    part = p
                    break
        if part is not None:
            break
    if part is None:
        return []
    import urllib.request
    url = ctx.server.url + part.get("key")
    req = urllib.request.Request(url, headers=ctx.server._headers())
    got, t0 = 0, time.time()
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            while time.time() - t0 < 15:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                got += len(chunk)
    except OSError as e:
        return [Finding("network.throughput", "warning", "Couldn't stream a test file from the server", str(e))]
    mbps = got * 8 / max(time.time() - t0, 0.001) / 1e6
    sev = "ok" if mbps >= 100 else ("warning" if mbps < 40 else "info")
    return [Finding("network.throughput", sev, "Server streamed a real file at %.0f Mbps to this machine" % mbps,
                    "That path includes the server's storage (local disk or NAS share) and its network link. "
                    "Below ~40 Mbps, 4K/high-bitrate files will buffer even on wired clients.",
                    evidence=["%s in %.1f s from %s" % (human_bytes(got), time.time() - t0, part.get("file", ""))])]
