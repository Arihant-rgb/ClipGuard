import subprocess
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from . import config as C
from .safety import check_url, confirm, log, probe_json


def _kind(ext: str):
    for k, exts in C.ALLOWED_EXT.items():
        if ext in exts:
            return k
    return None


def _ext_for(url: str, ctype: str):
    ext = Path(urlparse(url).path).suffix.lower()
    if ext in C.ALL_EXT:
        return ext
    return C.CONTENT_TYPE_EXT.get(ctype)


def download_to_quarantine(url: str) -> Path:
    """Stream a file into RAM-backed quarantine with every limit enforced.

    Manual redirects, each re-checked against network policy.
    """
    C.QUAR.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "Mozilla/5.0 (ClipGuard)"}
    cur = url
    with httpx.Client(follow_redirects=False, timeout=30, headers=headers) as client:
        for _ in range(6):
            host = check_url(cur)
            with client.stream("GET", cur) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    loc = r.headers.get("location", "")
                    if not loc:
                        raise ValueError("Redirect missing Location header")
                    cur = urljoin(cur, loc)
                    continue
                r.raise_for_status()
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                ok_type = (
                    ctype.startswith(("image/", "video/", "audio/"))
                    or ctype == "application/octet-stream"
                )
                if not ok_type or ctype == "image/svg+xml":
                    raise ValueError(f"Blocked content-type: {ctype or 'unknown'}")
                raw_len = r.headers.get("content-length")
                try:
                    length = int(raw_len) if raw_len else 0
                except ValueError:
                    length = 0
                if length > C.MAX_DOWNLOAD_BYTES:
                    raise ValueError("File too large")
                ext = _ext_for(cur, ctype)
                if not ext:
                    raise ValueError("Unsupported or unknown file type")
                size_txt = f"{length / 1e6:.1f} MB" if length else "unknown size"
                if not confirm(
                    f"Download this file?\n  URL:  {cur}\n  Host: {host}\n  Type: {ctype}  Size: {size_txt}"
                ):
                    raise PermissionError("User declined the download")
                dest = C.QUAR / f"{uuid.uuid4().hex}{ext}"
                total = 0
                try:
                    with open(dest, "wb") as f:
                        for chunk in r.iter_bytes(65536):
                            total += len(chunk)
                            if total > C.MAX_DOWNLOAD_BYTES:
                                raise ValueError("File exceeded size limit while downloading")
                            f.write(chunk)
                except Exception:
                    dest.unlink(missing_ok=True)
                    raise
                log("download", url=cur, bytes=total, ctype=ctype)
                return dest
    raise ValueError("Too many redirects")


def clam_scan(path: Path):
    """Run ClamAV scan on a quarantined file; fail closed on infection or scanner error."""
    r = subprocess.run(["clamscan", "--no-summary", str(path)], capture_output=True, text=True, timeout=300)
    if r.returncode == 1:
        raise ValueError("ClamAV flagged this file as infected. It was deleted.")
    if r.returncode != 0:
        raise RuntimeError(f"ClamAV error (file rejected to be safe): {r.stderr[-200:]}")


def sanitize(src: Path, kind: str, dst_base: Path) -> Path:
    """Re-encode into a fresh, clean file and strip metadata."""
    base = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file",
        "-i",
        str(src),
        "-map_metadata",
        "-1",
        "-sn",
        "-dn",
    ]
    if kind == "video":
        dst = dst_base.with_suffix(".mp4")
        args = [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
        ]
    elif kind == "audio":
        dst = dst_base.with_suffix(".m4a")
        args = ["-vn", "-c:a", "aac", "-b:a", "192k"]
    else:
        dst = dst_base.with_suffix(".png")
        args = ["-frames:v", "1"]
    r = subprocess.run(base + args + [str(dst)], capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError("Re-encode failed: " + r.stderr[-300:])
    return dst


def vet_and_promote(path: Path) -> Path:
    """Checks, then moves a clean copy into assets/. The quarantine copy is always deleted."""
    try:
        ext = path.suffix.lower()
        kind = _kind(ext)
        if not kind:
            raise ValueError("Extension not allowed")
        info = probe_json(path)
        fmt = info.get("format", {}).get("format_name", "")
        if fmt not in C.ALLOWED_FORMATS:
            raise ValueError(f"Container format '{fmt}' not allowed")
        types = {s.get("codec_type") for s in info.get("streams", [])}
        need = "audio" if kind == "audio" else "video"  # ffprobe reports images as a video stream
        if need not in types:
            raise ValueError("File content does not match its type")
        clam_scan(path)
        C.ASSETS.mkdir(parents=True, exist_ok=True)
        stem = C.ASSETS / f"{kind}_{uuid.uuid4().hex[:8]}"
        if C.REENCODE:
            final = sanitize(path, kind, stem)
        else:
            final = stem.with_suffix(ext)
            path.replace(final)
        log("vetted", file=str(final), kind=kind)
        return final
    finally:
        path.unlink(missing_ok=True)
