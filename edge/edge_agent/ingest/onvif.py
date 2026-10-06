"""ONVIF camera discovery on the store LAN (CV-FR-01, ``discover_onvif`` command).

WS-Discovery with the standard library only: a SOAP ``Probe`` for ``dn:NetworkVideoTransmitter``
is multicast to ``239.255.255.250:3702``; ``ProbeMatch`` answers are parsed for ``XAddrs`` (device
service URLs) and ``Scopes`` (``onvif://www.onvif.org/name/...``, ``hardware``, ``mfr`` ...), which
give manufacturer, model, name and hardware. Results are de-duplicated by IP address.

Stream URLs: with credentials and the optional ``onvif`` package (``onvif-zeep``) the media service
is queried (``GetProfiles`` / ``GetStreamUri``); otherwise common RTSP paths for the detected
manufacturer are suggested (without credentials – the user enters them in the wizard).
"""

from __future__ import annotations

import logging
import select
import socket
import time
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlparse

from cctv_contracts.commands import DiscoveredCamera, DiscoverResult

log = logging.getLogger(__name__)

MULTICAST = ("239.255.255.250", 3702)
MAX_RESPONSE = 65_535

PROBE_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"'
    ' xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing"'
    ' xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"'
    ' xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
    "<e:Header>"
    "<w:MessageID>uuid:{message_id}</w:MessageID>"
    '<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
    '<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>'
    "</e:Header>"
    "<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body>"
    "</e:Envelope>"
)

RTSP_GUESSES: dict[str, tuple[str, ...]] = {
    "hikvision": ("rtsp://{ip}:554/Streaming/Channels/101", "rtsp://{ip}:554/Streaming/Channels/102"),
    "dahua": ("rtsp://{ip}:554/cam/realmonitor?channel=1&subtype=0", "rtsp://{ip}:554/cam/realmonitor?channel=1&subtype=1"),
    "axis": ("rtsp://{ip}/axis-media/media.amp",),
    "uniview": ("rtsp://{ip}:554/media/video1", "rtsp://{ip}:554/media/video2"),
    "hanwha": ("rtsp://{ip}:554/profile2/media.smp",),
    "reolink": ("rtsp://{ip}:554/h264Preview_01_main", "rtsp://{ip}:554/h264Preview_01_sub"),
    "tp-link": ("rtsp://{ip}:554/stream1", "rtsp://{ip}:554/stream2"),
    "ezviz": ("rtsp://{ip}:554/H.264",),
}
GENERIC_GUESSES = ("rtsp://{ip}:554/stream1", "rtsp://{ip}:554/live", "rtsp://{ip}:554/h264", "rtsp://{ip}:554/11")


def build_probe(message_id: str | None = None) -> bytes:
    return PROBE_TEMPLATE.format(message_id=message_id or str(uuid.uuid4())).encode("utf-8")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def parse_scopes(scopes: str) -> dict[str, str]:
    """``onvif://www.onvif.org/<key>/<value>`` -> ``{key: value}`` (first value wins)."""
    out: dict[str, str] = {}
    for s in scopes.split():
        if not s.lower().startswith("onvif://www.onvif.org/"):
            continue
        parts = s[len("onvif://www.onvif.org/") :].split("/", 1)
        if len(parts) == 2 and parts[1]:
            key = parts[0].lower()
            out.setdefault(key, unquote(parts[1]).replace("_", " ").strip())
    return out


def guess_rtsp_urls(ip: str, manufacturer: str | None) -> list[str]:
    m = (manufacturer or "").lower()
    for key, urls in RTSP_GUESSES.items():
        if key in m:
            return [u.format(ip=ip) for u in urls]
    return [u.format(ip=ip) for u in GENERIC_GUESSES]


def parse_probe_matches(data: bytes, sender_ip: str | None = None) -> list[DiscoveredCamera]:
    if len(data) > MAX_RESPONSE or b"<!ENTITY" in data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    cams: list[DiscoveredCamera] = []
    for match in (el for el in root.iter() if _local(el.tag) == "ProbeMatch"):
        xaddrs: list[str] = []
        scopes = ""
        types = ""
        for child in match.iter():
            name = _local(child.tag)
            if name == "XAddrs" and child.text:
                xaddrs = child.text.split()
            elif name == "Scopes" and child.text:
                scopes = child.text
            elif name == "Types" and child.text:
                types = child.text
        if types and "NetworkVideoTransmitter" not in types and "Device" not in types:
            continue
        sc = parse_scopes(scopes)
        xaddr = next((x for x in xaddrs if x.lower().startswith("http")), xaddrs[0] if xaddrs else None)
        host = urlparse(xaddr).hostname if xaddr else None
        address = host or sender_ip
        if not address:
            continue
        name = sc.get("name")
        manufacturer = sc.get("mfr") or sc.get("manufacturer") or (name.split()[0] if name else None)
        cams.append(
            DiscoveredCamera(
                address=address,
                xaddr=xaddr,
                manufacturer=manufacturer,
                model=sc.get("model") or sc.get("hardware"),
                name=name,
                hardware=sc.get("hardware"),
            )
        )
    return cams


def _onvif_stream_urls(cam: DiscoveredCamera, username: str, password: str, timeout: float) -> list[str] | None:
    try:
        from onvif import ONVIFCamera  # optional dependency (onvif-zeep)
    except ImportError:
        return None
    try:
        parsed = urlparse(cam.xaddr or "")
        port = parsed.port or 80
        device = ONVIFCamera(cam.address, port, username, password)
        media = device.create_media_service()
        urls: list[str] = []
        for profile in media.GetProfiles():
            req = media.create_type("GetStreamUri")
            req.ProfileToken = profile.token
            req.StreamSetup = {"Stream": "RTP-Unicast", "Transport": {"Protocol": "RTSP"}}
            uri = media.GetStreamUri(req).Uri
            if uri and uri not in urls:
                urls.append(uri)
        return urls
    except Exception as exc:  # auth failure, timeouts, odd firmware
        log.info("ONVIF media query failed for %s: %s", cam.address, exc)
        return None


def discover(
    timeout: float = 4.0,
    username: str | None = None,
    password: str | None = None,
    *,
    target: tuple[str, int] = MULTICAST,
) -> DiscoverResult:
    """Run WS-Discovery for ``timeout`` seconds and return the de-duplicated cameras."""
    found: dict[str, DiscoveredCamera] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.bind(("", 0))
        sock.setblocking(False)
        probe = build_probe()
        for _ in range(2):  # UDP: send twice
            try:
                sock.sendto(probe, target)
            except OSError as exc:
                log.warning("WS-Discovery probe could not be sent: %s", exc)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            ready, _, _ = select.select([sock], [], [], min(remaining, 0.5))
            if not ready:
                continue
            try:
                data, addr = sock.recvfrom(MAX_RESPONSE)
            except OSError:
                continue
            for cam in parse_probe_matches(data, addr[0]):
                found.setdefault(cam.address, cam)
    finally:
        sock.close()
    cams: list[DiscoveredCamera] = []
    for cam in found.values():
        urls = _onvif_stream_urls(cam, username, password or "", timeout) if username else None
        if urls:
            cam.stream_urls = urls
            cam.requires_auth = True
        else:
            cam.stream_urls = guess_rtsp_urls(cam.address, cam.manufacturer)
            cam.requires_auth = True
        cams.append(cam)
    cams.sort(key=lambda c: tuple(int(p) if p.isdigit() else 0 for p in c.address.split(".")))
    return DiscoverResult(cameras=cams)
