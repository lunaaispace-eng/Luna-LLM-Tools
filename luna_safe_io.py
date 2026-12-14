"""Checks shared by the nodes that take a link or a path (Comfy Registry flags ssrf, arbitrary-file-read,
path-traversal; design plans/2026-12-14-key-endpoint-guard-design.md, rules 2 and 3).

Holds no node and is not registered. Plain standard library.

- `check_public_url` / `open_public`: a link typed into (or returned to) a node is fetched only from the public
  internet: http / https, and the host plus every redirect resolve to global addresses only.
- `media_kind` / `require_media`: a path opens only an image, video or audio file, by extension (the same
  mimetypes lookup as ComfyUI's `folder_paths.filter_files_content_types`).
- `require_bare_name` / `is_inside`: a name that belongs to a folder stays inside it.
"""
import http.client
import ipaddress
import mimetypes
import os
import socket
import urllib.request
from urllib.parse import urlsplit

# ComfyUI's own map first (webp), then the mimetypes guess; the fixed table keeps the answer the same on a
# machine whose registry knows fewer types.
_EXTRA = {
    "webp": "image", "avif": "image", "jfif": "image", "bmp": "image", "tif": "image", "tiff": "image",
    "mkv": "video", "mov": "video", "webm": "video", "mp4": "video", "m4v": "video", "avi": "video",
    "flac": "audio", "wav": "audio", "mp3": "audio", "ogg": "audio", "m4a": "audio", "opus": "audio", "aac": "audio",
}
_KINDS = ("image", "video", "audio")
_NT = os.name == "nt"


def refuse_unc(path) -> str:
    """The path, unless it is a network path (\\\\server, //server, \\\\?\\UNC, \\\\.\\): Windows would connect
    over SMB when it is opened, and can hand over the user's credentials. Checked before anything touches the disk."""
    s = str(path or "").strip()
    if s.startswith(("\\\\", "//")):
        raise RuntimeError(f"{path}: network (UNC) paths are refused; use a path on a local drive.")
    return str(path)


def media_kind(path) -> str | None:
    """"image", "video", "audio", or None for any other file (by its last extension)."""
    name = str(path)
    ext = name.rsplit(".", 1)[-1].lower() if "." in os.path.basename(name) else ""
    if not ext:
        return None
    if ext in _EXTRA:
        return _EXTRA[ext]
    mime, _ = mimetypes.guess_type("x." + ext, strict=False)
    kind = mime.split("/")[0] if mime else None
    return kind if kind in _KINDS else None


def require_media(path, kinds) -> str:
    """The path itself when it is one of `kinds` (a tuple of image / video / audio), else a RuntimeError naming it."""
    refuse_unc(path)
    if media_kind(path) not in tuple(kinds):
        raise RuntimeError(f"{path}: this node opens only {' / '.join(kinds)} files (by their extension), "
                           f"so it will not read that file.")
    return str(path)


def require_bare_name(name) -> str:
    """A file name with no folder part (no separators, no `..`, no drive)."""
    s = str(name or "")
    colon = ":" in s and (_NT or bool(os.path.splitdrive(s)[0]))  # a drive, or a stream name on Windows
    if (not s or s in (".", "..") or "/" in s or "\\" in s or colon
            or os.sep in s or (os.altsep and os.altsep in s)):
        raise RuntimeError(f"{s!r} is not a plain file name (no folders, no '..'); it is refused.")
    return s


def is_inside(path, folder) -> bool:
    """True when `path` really lies inside `folder` (links and `..` resolved)."""
    try:
        base = os.path.realpath(folder)
        real = os.path.realpath(path)
        return os.path.commonpath([base, real]) == base and real != base
    except ValueError:
        return False


def _global(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast
            or ip.is_unspecified):
        return False
    return ip.is_global


def check_public_url(url: str, https_only: bool = False) -> str:
    """The url when it is http(s) and its host resolves only to public addresses; else a RuntimeError."""
    parts = urlsplit(str(url or "").strip())
    allowed = ("https",) if https_only else ("http", "https")
    if parts.scheme.lower() not in allowed:
        raise RuntimeError(f"Refused link {url!r}: only {' / '.join(allowed)} links from the public internet are fetched.")
    host = parts.hostname
    if not host:
        raise RuntimeError(f"Refused link {url!r}: no host.")
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme.lower() == "https" else 80),
                                   type=socket.SOCK_STREAM)
    except OSError as e:
        raise RuntimeError(f"Refused link {url!r}: the host does not resolve ({e}).") from None
    addrs = {i[4][0] for i in infos}
    if not addrs or not all(_global(a) for a in addrs):
        raise RuntimeError(f"Refused link {url!r}: the host is not on the public internet "
                           "(loopback, private, link-local, reserved or multicast address).")
    return str(url).strip()


def _peer_public(sock) -> bool:
    return _global(sock.getpeername()[0])


def _proxied() -> bool:
    return bool(urllib.request.getproxies())


class _PublicHTTPConnection(http.client.HTTPConnection):
    """Checks the address actually connected to (urllib resolves the host again at connect: DNS rebinding)."""

    def connect(self):
        super().connect()
        if not _proxied() and not _peer_public(self.sock):
            self.close()
            raise RuntimeError(f"Refused link: {self.host} connected to a non-public address.")


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        if not _proxied() and not _peer_public(self.sock):
            self.close()
            raise RuntimeError(f"Refused link: {self.host} connected to a non-public address.")


class _PublicHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_PublicHTTPConnection, req)


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPSConnection, req)


class PublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only when its target passes `check_public_url` too."""

    def __init__(self, https_only: bool = False):
        self.https_only = https_only

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public_url(newurl, self.https_only)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(req, timeout):
    opener = urllib.request.build_opener(PublicRedirectHandler(https_only=getattr(req, "_luna_https_only", False)),
                                         _PublicHTTPHandler, _PublicHTTPSHandler)
    return opener.open(req, timeout=timeout)


def open_public(req: urllib.request.Request, timeout: float, https_only: bool = False):
    """urlopen for a link that is not a fixed provider address: checked first, redirects checked too."""
    check_public_url(req.full_url, https_only)
    req._luna_https_only = https_only
    return _open(req, timeout)
