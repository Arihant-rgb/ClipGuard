import re
import subprocess
import tempfile
from pathlib import Path

from .. import config as C
from ..llm import describe
from ..safety import log, out_path, probe_json, safe_path

VENC = (
    ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-pix_fmt", "yuv420p"]
    if C.USE_NVENC
    else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
)
AENC = ["-c:a", "aac", "-b:a", "160k"]
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
POS = {
    "top-left": "20:20",
    "top-right": "W-w-20:20",
    "bottom-left": "20:H-h-20",
    "bottom-right": "W-w-20:H-h-20",
    "center": "(W-w)/2:(H-h)/2",
}


def _inp(p: Path):
    return ["-protocol_whitelist", "file", "-i", str(p)]


def _ff(args, timeout=1800):
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-n"] + args
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + r.stderr[-700:])


def _src(p) -> Path:
    return safe_path(p, must_exist=True)


def _has_audio(p: Path) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe_json(p)["streams"])


def _duration(p: Path) -> float:
    return float(probe_json(p)["format"].get("duration", 0) or 0)


def _done(dst: Path) -> str:
    log("edit", output=str(dst))
    return f"OK: {dst.relative_to(C.WORKSPACE)} ({_duration(dst):.1f}s, {dst.stat().st_size / 1e6:.1f} MB)"


def list_files(folder: str = "input") -> str:
    """List the files in a workspace folder.

    Args:
        folder: one of input, assets, output
    """
    d = safe_path(folder)
    d.mkdir(parents=True, exist_ok=True)
    rows = [f"{f.name}  ({f.stat().st_size / 1e6:.1f} MB)" for f in sorted(d.iterdir()) if f.is_file()]
    return "\n".join(rows) or "(empty)"


def probe(video: str) -> str:
    """Show duration, resolution, fps and streams of a media file.

    Args:
        video: path like input/clip.mp4
    """
    info = probe_json(_src(video))
    lines = [f"duration: {float(info['format'].get('duration', 0) or 0):.2f}s"]
    for s in info["streams"]:
        if s["codec_type"] == "video":
            lines.append(f"video: {s.get('codec_name')} {s.get('width')}x{s.get('height')} fps={s.get('r_frame_rate')}")
        elif s["codec_type"] == "audio":
            lines.append(f"audio: {s.get('codec_name')} {s.get('sample_rate')}Hz")
    return "\n".join(lines)


def trim(video: str, start: float, end: float, output: str) -> str:
    """Keep only the part of a video between start and end.

    Args:
        video: source path (input/..., assets/... or output/...)
        start: start time in seconds
        end: end time in seconds
        output: NEW file name, e.g. part1.mp4
    """
    if float(start) < 0:
        raise ValueError("start must be non-negative")
    if float(end) <= float(start):
        raise ValueError("end must be greater than start")
    dst = out_path(output)
    _ff(_inp(_src(video)) + ["-ss", f"{float(start):.3f}", "-to", f"{float(end):.3f}"] + VENC + AENC + [str(dst)])
    return _done(dst)


def concat(videos: list[str], output: str) -> str:
    """Join several videos in order. All are scaled to 1280x720 at 30 fps.

    Args:
        videos: list of video paths in the order they should play
        output: NEW file name, e.g. joined.mp4
    """
    if len(videos) < 2:
        raise ValueError("Need at least two videos")
    dst = out_path(output)
    args, parts, idx = [], [], 0
    for i, v in enumerate(videos):
        p = _src(v)
        args += _inp(p)
        vi = idx
        idx += 1
        if _has_audio(p):
            asrc = f"[{vi}:a]"
        else:
            args += ["-f", "lavfi", "-t", f"{_duration(p):.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
            asrc = f"[{idx}:a]"
            idx += 1
        parts.append(
            f"[{vi}:v]scale=1280:720:force_original_aspect_ratio=decrease,"
            f"pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[v{i}];"
            f"{asrc}aresample=44100,aformat=channel_layouts=stereo[a{i}]"
        )
    cat = "".join(f"[v{i}][a{i}]" for i in range(len(videos))) + f"concat=n={len(videos)}:v=1:a=1[v][a]"
    _ff(args + ["-filter_complex", ";".join(parts + [cat]), "-map", "[v]", "-map", "[a]"] + VENC + AENC + [str(dst)])
    return _done(dst)


def remove_silence(video: str, output: str, noise_db: float = -35.0, min_silence: float = 0.6) -> str:
    """Automatically cut out silent parts of a video.

    Args:
        video: source path
        output: NEW file name
        noise_db: loudness below which counts as silence (default -35)
        min_silence: shortest silence to remove, in seconds (default 0.6)
    """
    src = _src(video)
    if not _has_audio(src):
        return "Video has no audio stream; nothing to cut."
    dst = out_path(output)
    dur = _duration(src)
    r = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-protocol_whitelist",
            "file",
            "-i",
            str(src),
            "-af",
            f"silencedetect=noise={float(noise_db)}dB:d={float(min_silence)}",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=1800,
    )
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", r.stderr)]
    if len(starts) > len(ends):
        ends.append(dur)
    keep, cur = [], 0.0
    for s, e in zip(starts, ends):
        s = max(s, 0.0)
        if s > cur + 0.05:
            keep.append((cur, s))
        cur = max(cur, e)
    if cur < dur - 0.05:
        keep.append((cur, dur))
    if not keep:
        raise ValueError("Nothing left after removing silence; try a lower noise_db")
    if not starts:
        return "No silence found; nothing to cut."
    if len(keep) > 300:
        raise ValueError("Too many segments; increase min_silence")
    expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in keep)
    fg = f"[0:v]select='{expr}',setpts=N/FRAME_RATE/TB[v];[0:a]aselect='{expr}',asetpts=N/SR/TB[a]"
    _ff(_inp(src) + ["-filter_complex", fg, "-map", "[v]", "-map", "[a]"] + VENC + AENC + [str(dst)])
    return _done(dst)


def speed(video: str, factor: float, output: str) -> str:
    """Change playback speed.

    Args:
        video: source path
        factor: between 0.5 (slow) and 2.0 (fast)
        output: NEW file name
    """
    f = float(factor)
    if not 0.5 <= f <= 2.0:
        raise ValueError("factor must be between 0.5 and 2.0")
    src, dst = _src(video), out_path(output)
    if _has_audio(src):
        fg = f"[0:v]setpts=PTS/{f}[v];[0:a]atempo={f}[a]"
        maps = ["-map", "[v]", "-map", "[a]"]
    else:
        fg = f"[0:v]setpts=PTS/{f}[v]"
        maps = ["-map", "[v]"]
    _ff(_inp(src) + ["-filter_complex", fg] + maps + VENC + AENC + [str(dst)])
    return _done(dst)


def add_caption(video: str, text: str, output: str, position: str = "bottom") -> str:
    """Burn meme-style white text with a black outline onto a video.

    Args:
        video: source path
        text: short caption (one line works best)
        output: NEW file name
        position: top, center or bottom
    """
    ys = {"top": "h*0.08", "center": "(h-th)/2", "bottom": "h-th-h*0.08"}
    if position not in ys:
        raise ValueError("position must be top, center or bottom")
    src, dst = _src(video), out_path(output)
    with tempfile.NamedTemporaryFile(
        "w", suffix=".txt", dir=tempfile.gettempdir(), delete=False, encoding="utf-8"
    ) as tf:
        tf.write(text[:200])  # text goes through a file, so it can never inject filter syntax
        tpath = tf.name
    try:
        vf = (
            f"drawtext=fontfile={FONT}:textfile={tpath}:fontcolor=white:fontsize=h/14:"
            f"borderw=4:bordercolor=black:x=(w-text_w)/2:y={ys[position]}"
        )
        _ff(_inp(src) + ["-vf", vf] + VENC + ["-c:a", "copy", str(dst)])
    finally:
        Path(tpath).unlink(missing_ok=True)
    return _done(dst)


def overlay_image(
    video: str,
    image: str,
    output: str,
    position: str = "bottom-right",
    width: int = 200,
    start: float = 0.0,
    end: float = 9999.0,
) -> str:
    """Place an image/sticker/GIF on top of a video for a time range.

    Args:
        video: base video path
        image: image path (usually in assets/)
        output: NEW file name
        position: top-left, top-right, bottom-left, bottom-right or center
        width: overlay width in pixels
        start: when it appears (seconds)
        end: when it disappears (seconds)
    """
    if position not in POS:
        raise ValueError(f"position must be one of {list(POS)}")
    base, img, dst = _src(video), _src(image), out_path(output)
    fg = (
        f"[1:v]scale={int(width)}:-1[ov];"
        f"[0:v][ov]overlay={POS[position]}:enable='between(t,{float(start)},{float(end)})'[v]"
    )
    _ff(_inp(base) + _inp(img) + ["-filter_complex", fg, "-map", "[v]", "-map", "0:a?"] + VENC + ["-c:a", "copy", str(dst)])
    return _done(dst)


def mix_audio(
    video: str, audio: str, output: str, volume: float = 0.5, replace_original: bool = False
) -> str:
    """Add music or a sound effect to a video.

    Args:
        video: base video path
        audio: audio path (usually in assets/)
        output: NEW file name
        volume: loudness of the added audio, 0.0 to 2.0
        replace_original: true to drop the original audio
    """
    v = float(volume)
    if not 0.0 <= v <= 2.0:
        raise ValueError("volume must be 0.0 to 2.0")
    base, aud, dst = _src(video), _src(audio), out_path(output)
    if replace_original or not _has_audio(base):
        fg = f"[1:a]volume={v}[a]"
        extra = ["-shortest"]
    else:
        fg = f"[1:a]volume={v}[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0[a]"
        extra = []
    _ff(_inp(base) + _inp(aud) + ["-filter_complex", fg, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k"] + extra + [str(dst)])
    return _done(dst)


_whisper = None


def transcribe(video: str, start: float = 0.0) -> str:
    """Transcribe speech locally with timestamps, so you can cut by what is said.

    Args:
        video: source path
        start: only return text after this many seconds (use it to continue a long transcript)
    """
    global _whisper
    from faster_whisper import WhisperModel

    if _whisper is None:
        _whisper = WhisperModel("small", device="cpu", compute_type="int8")
    segs, _ = _whisper.transcribe(str(_src(video)), vad_filter=True)
    out, used = [], 0
    for s in segs:
        if s.end < start:
            continue
        line = f"[{s.start:.1f}-{s.end:.1f}] {s.text.strip()}"
        if used + len(line) > 3500:
            out.append(f"[truncated: call transcribe again with start={s.start:.1f}]")
            break
        out.append(line)
        used += len(line)
    return "\n".join(out) or "(no speech found)"


def describe_frame(video: str, time: float, question: str = "Describe this frame.") -> str:
    """Look at one frame of a video with the vision model.

    Args:
        video: source path
        time: timestamp in seconds
        question: what to look for
    """
    with tempfile.TemporaryDirectory(dir=tempfile.gettempdir()) as td:
        png = Path(td) / "f.png"
        r = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "file",
                "-ss",
                f"{float(time):.3f}",
                "-i",
                str(_src(video)),
                "-frames:v",
                "1",
                str(png),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if r.returncode != 0 or not png.exists():
            raise RuntimeError("Could not extract frame")
        return describe(question, png.read_bytes())
