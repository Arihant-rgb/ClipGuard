import ipaddress
import json
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

from . import config as C

# ---------- logging & confirmation ----------


def log(event: str, **data):
    """Append a structured JSONL audit event to logs/actions.jsonl."""
    C.LOGS.mkdir(parents=True, exist_ok=True)
    rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **data}
    with open(C.LOGS / "actions.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def confirm(msg: str) -> bool:
    """Prompt the human operator for explicit yes/no approval."""
    ans = input(f"\n[CONFIRM] {msg}\n  Allow? [y/N] ").strip().lower()
    log("confirm", msg=msg, answer=ans)
    return ans in ("y", "yes")


# ---------- path confinement ----------


def safe_path(p, *, must_exist=False, allow=("input", "assets", "output")) -> Path:
    """Resolve a path and enforce confinement inside allowed workspace subdirectories."""
    path = Path(str(p))
    if not path.is_absolute():
        path = C.WORKSPACE / path
    path = path.resolve()  # follows symlinks, collapses ".."
    ok = any(path == C.WORKSPACE / a or (C.WORKSPACE / a) in path.parents for a in allow)
    if not ok:
        raise PermissionError(f"Path not allowed. Use only: {', '.join(allow)}")
    if must_exist and not path.exists():
        raise FileNotFoundError(f"No such file: {p}")
    return path


def out_path(name: str, allowed_exts: set[str] | None = None, allow_overwrite: bool = False) -> Path:
    """Validate a plain output filename and return its path in output/."""
    if any(x in name for x in ("/", "\\", "..")) or not name:
        raise ValueError("Output must be a plain file name like clip1.mp4")
    exts = allowed_exts if allowed_exts is not None else C.ALL_EXT
    if Path(name).suffix.lower() not in exts:
        raise ValueError(f"Output extension must be one of {sorted(exts)}")
    dst = C.OUTPUT / name
    if dst.exists() and not allow_overwrite:
        raise FileExistsError("That output name already exists. Choose a new name.")
    C.OUTPUT.mkdir(parents=True, exist_ok=True)
    return dst


def asset_path(name: str, allowed_exts: set[str] | None = None) -> Path:
    """Validate a plain asset filename and return its non-existing path in assets/."""
    if any(x in name for x in ("/", "\\", "..")) or not name:
        raise ValueError("Asset output must be a plain file name like diagram1.png")
    exts = allowed_exts if allowed_exts is not None else C.ALLOWED_EXT["image"]
    if Path(name).suffix.lower() not in exts:
        raise ValueError(f"Asset extension must be one of {sorted(exts)}")
    dst = C.ASSETS / name
    if dst.exists():
        raise FileExistsError("That asset name already exists. Choose a new name.")
    C.ASSETS.mkdir(parents=True, exist_ok=True)
    return dst


# ---------- network policy ----------


def _ip_is_blocked(ip) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _check_host_dns(host: str) -> tuple[bool, bool]:
    """Return (is_private, dns_failed) for a hostname or IP literal."""
    host = (host or "").lower().strip("[]")
    if not host or host in ("localhost", "host.docker.internal") or host.endswith(
        (".local", ".internal", ".localhost")
    ):
        return True, False
    try:
        literal_ip = ipaddress.ip_address(host.split("%")[0])
        mapped = getattr(literal_ip, "ipv4_mapped", None)
        return (_ip_is_blocked(literal_ip) or (mapped is not None and _ip_is_blocked(mapped))), False
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True, True
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        mapped = getattr(ip, "ipv4_mapped", None)
        if _ip_is_blocked(ip) or (mapped is not None and _ip_is_blocked(mapped)):
            return True, False
    return False, False


def host_is_private(host: str) -> bool:
    """Return True if host resolves to a private, local, or unresolvable address."""
    is_priv, _dns_failed = _check_host_dns(host)
    return is_priv


_approved = set(C.SEED_DOMAINS)
_denied = set()


def domain_ok(host: str) -> bool:
    """Check whether host matches an approved domain or subdomain."""
    return any(host == d or host.endswith("." + d) for d in _approved)


def check_url(url: str, ask: bool = True) -> str:
    """Return the host if allowed, else raise PermissionError/ConnectionError."""
    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise PermissionError("Only http/https URLs are allowed")
    host = (u.hostname or "").lower()
    is_priv, dns_failed = _check_host_dns(host)
    if dns_failed:
        raise ConnectionError(f"DNS lookup failed for {host}; check container internet/DNS")
    if is_priv:
        raise PermissionError("Internal/private addresses are blocked")
    if domain_ok(host):
        return host
    if host in _denied:
        raise PermissionError(f"Domain {host} was denied by the user")
    if ask and C.ASK_FOR_NEW_DOMAINS and confirm(f"The agent wants to access a NEW domain: {host}"):
        _approved.add(host)
        return host
    _denied.add(host)
    raise PermissionError(f"Domain {host} is not approved")


# ---------- ffprobe ----------


def probe_json(path: Path) -> dict:
    """Inspect a local media file with ffprobe using only the file protocol."""
    r = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if r.returncode != 0:
        raise ValueError("Not a valid media file (ffprobe failed)")
    return json.loads(r.stdout)
