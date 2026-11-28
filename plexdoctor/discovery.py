"""Find Plex Media Servers and Plex players (GDM) on the local network. TVs/streaming devices: see players.py.

Order: GDM broadcast (what Plex apps use) -> TCP scan of local /24 subnets -> manual URLs from config.
"""
from __future__ import annotations

import concurrent.futures as cf
import ipaddress
import socket
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .util import http, local_ipv4, tcp_open

GDM_SERVER_PORTS = (32414, 32410, 32412, 32413)
GDM_MSG = b"M-SEARCH * HTTP/1.1\r\n\r\n"


@dataclass
class FoundServer:
    url: str
    name: str = ""
    machine_id: str = ""
    version: str = ""
    sources: List[str] = field(default_factory=list)


@dataclass
class FoundPlayer:
    address: str
    name: str
    product: str = ""
    kind: str = ""              # "plex-player", "roku", "firetv", "cast" or "smarttv"
    extra: Dict[str, str] = field(default_factory=dict)


def _parse_gdm(payload: bytes) -> Dict[str, str]:
    out = {}
    for line in payload.decode("utf-8", "replace").split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def gdm_search(timeout: float = 2.5, bind_ip: Optional[str] = None):
    """Broadcast GDM M-SEARCH. Returns (servers, players)."""
    servers: Dict[str, FoundServer] = {}
    players: Dict[str, FoundPlayer] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.3)
    try:
        sock.bind((bind_ip or local_ipv4() or "", 0))
        targets = {"255.255.255.255"}
        ip = bind_ip or local_ipv4()
        if ip:
            targets.add(str(ipaddress.ip_network(ip + "/24", strict=False).broadcast_address))
        for t in targets:
            for p in GDM_SERVER_PORTS:
                try:
                    sock.sendto(GDM_MSG, (t, p))
                except OSError:
                    pass
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, (addr, _port) = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            info = _parse_gdm(data)
            ctype = info.get("Content-Type", "")
            if ctype == "plex/media-server":
                url = "http://%s:%s" % (addr, info.get("Port", "32400"))
                s = servers.setdefault(url, FoundServer(url=url))
                s.name = info.get("Name", s.name)
                s.machine_id = info.get("Resource-Identifier", s.machine_id)
                s.version = info.get("Version", s.version)
                if "gdm" not in s.sources:
                    s.sources.append("gdm")
            elif ctype == "plex/media-player":
                players[addr] = FoundPlayer(addr, info.get("Name", addr), info.get("Product", ""), "plex-player",
                                            {"version": info.get("Version", "")})
    finally:
        sock.close()
    return list(servers.values()), list(players.values())


def identify(url: str, timeout: float = 3) -> Optional[FoundServer]:
    r = http("GET", url.rstrip("/") + "/identity", timeout=timeout)
    root = r.xml()
    if r.status != 200 or root is None or root.get("machineIdentifier") is None:
        return None
    return FoundServer(url=url.rstrip("/"), machine_id=root.get("machineIdentifier", ""),
                       version=root.get("version", ""), sources=["identity"])


def scan_subnets(subnets: List[str], port: int = 32400, workers: int = 128) -> List[FoundServer]:
    hosts = []
    for net in subnets:
        try:
            hosts.extend(str(h) for h in ipaddress.ip_network(net, strict=False).hosts())
        except ValueError:
            continue
    found = []
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for host, ok in zip(hosts, ex.map(lambda h: tcp_open(h, port, 0.5), hosts)):
            if ok:
                s = identify("http://%s:%d" % (host, port))
                if s:
                    s.sources = ["scan"]
                    found.append(s)
    return found


def default_subnets() -> List[str]:
    ip = local_ipv4()
    return [str(ipaddress.ip_network(ip + "/24", strict=False))] if ip else []


def discover_servers(extra_subnets: Optional[List[str]] = None, manual_urls: Optional[List[str]] = None,
                     scan: bool = True) -> List[FoundServer]:
    found: Dict[str, FoundServer] = {}
    gdm_servers, _ = gdm_search()
    for s in gdm_servers:
        found[s.machine_id or s.url] = s
    for url in manual_urls or []:
        s = identify(url)
        if s:
            key = s.machine_id or s.url
            if key in found:
                found[key].sources.append("config")
            else:
                s.sources = ["config"]
                found[key] = s
    if scan and (not found or extra_subnets):
        for s in scan_subnets((extra_subnets or []) + ([] if found else default_subnets())):
            key = s.machine_id or s.url
            found.setdefault(key, s)
    return list(found.values())
