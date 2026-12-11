import math
import os
import re
import subprocess
import tempfile
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path

from .. import config as C
from ..llm import describe
from ..safety import asset_path, log, out_path, probe_json, safe_path

VENC = (
    ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-pix_fmt", "yuv420p"]
    if C.USE_NVENC
    else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
)
AENC = ["-c:a", "aac", "-b:a", "160k"]
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
POS = {
    "top-left": "20:20",
    "top-right": "W-w-20:20",
    "bottom-left": "20:H-h-20",
    "bottom-right": "W-w-20:H-h-20",
    "center": "(W-w)/2:(H-h)/2",
}
XFADE_TYPES = {
    "fade",
    "wipeleft",
    "wiperight",
    "slideleft",
    "slideright",
    "dissolve",
    "circleopen",
    "smoothleft",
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


def _fmt_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_mlt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _load_font(size: int, bold: bool = False):
    from PIL import ImageFont

    path = FONT if bold else FONT_REG
    if Path(path).exists():
        return ImageFont.truetype(path, size)
    return ImageFont.load_default()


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
        output: NEW plain file name, e.g. part1.mp4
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
        output: NEW plain file name, e.g. joined.mp4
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


def xfade_concat(videos: list[str], output: str, transition: str = "fade", duration: float = 0.6) -> str:
    """Join 2+ videos with smooth visual and audio transitions.

    Args:
        videos: list of video paths in play order
        output: NEW plain file name, e.g. smooth.mp4
        transition: fade, wipeleft, wiperight, slideleft, slideright, dissolve, circleopen, or smoothleft
        duration: transition length in seconds (0.1 to 2.0)
    """
    if len(videos) < 2:
        raise ValueError("Need at least two videos")
    if transition not in XFADE_TYPES:
        raise ValueError(f"transition must be one of {sorted(XFADE_TYPES)}")
    d = float(duration)
    if not 0.1 <= d <= 2.0:
        raise ValueError("duration must be between 0.1 and 2.0 seconds")
    dst = out_path(output)
    args, parts, durs, idx = [], [], [], 0
    for i, v in enumerate(videos):
        p = _src(v)
        dur = _duration(p)
        if dur <= d + 0.1:
            raise ValueError(f"{v} is too short ({dur:.2f}s) for a {d:.2f}s transition")
        durs.append(dur)
        args += _inp(p)
        vi = idx
        idx += 1
        if _has_audio(p):
            asrc = f"[{vi}:a]"
        else:
            args += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
            asrc = f"[{idx}:a]"
            idx += 1
        parts.append(
            f"[{vi}:v]scale=1280:720:force_original_aspect_ratio=decrease,"
            f"pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p,settb=AVTB[v{i}];"
            f"{asrc}aresample=44100,aformat=channel_layouts=stereo[a{i}]"
        )
    cur_v, cur_a, total_dur = "[v0]", "[a0]", durs[0]
    for i in range(1, len(videos)):
        offset = max(0.05, total_dur - d)
        nxt_v, nxt_a = f"[xv{i}]", f"[xa{i}]"
        parts.append(f"{cur_v}[v{i}]xfade=transition={transition}:duration={d:.3f}:offset={offset:.3f}{nxt_v}")
        parts.append(f"{cur_a}[a{i}]acrossfade=d={d:.3f}{nxt_a}")
        cur_v, cur_a = nxt_v, nxt_a
        total_dur += durs[i] - d
    _ff(args + ["-filter_complex", ";".join(parts), "-map", cur_v, "-map", cur_a] + VENC + AENC + [str(dst)])
    return _done(dst)


def remove_silence(video: str, output: str, noise_db: float = -35.0, min_silence: float = 0.6) -> str:
    """Automatically cut out silent parts of a video.

    Args:
        video: source path
        output: NEW plain file name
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
        output: NEW plain file name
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
        text: short caption (plain text, one line works best)
        output: NEW plain file name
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
    """Place an image/sticker/diagram on top of a video for a time range.

    Args:
        video: base video path
        image: image path (usually in assets/)
        output: NEW plain file name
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
        output: NEW plain file name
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


def _get_whisper():
    global _whisper
    from faster_whisper import WhisperModel

    if _whisper is None:
        _whisper = WhisperModel("small", device="cpu", compute_type="int8")
    return _whisper


def transcribe(video: str, start: float = 0.0) -> str:
    """Transcribe speech locally with timestamps, so you can cut by what is said.

    Args:
        video: source path
        start: only return text after this many seconds (use it to continue a long transcript)
    """
    segs, _ = _get_whisper().transcribe(str(_src(video)), vad_filter=True)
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


def generate_subtitles(video: str, output: str = "subtitles.srt", language: str = "") -> str:
    """Generate a timed .srt subtitle file in output/ using local Whisper.

    Args:
        video: source video path (e.g. input/dms.mp4)
        output: NEW plain .srt filename, e.g. dms_subs.srt
        language: optional ISO code like 'en' (leave empty to auto-detect)
    """
    src = _src(video)
    dst = out_path(output, allowed_exts={".srt"})
    kw = {"vad_filter": True}
    if language.strip():
        kw["language"] = language.strip()
    segs, _ = _get_whisper().transcribe(str(src), **kw)
    blocks = []
    for idx, s in enumerate(segs, 1):
        txt = s.text.strip()
        if txt:
            blocks.append(f"{idx}\n{_fmt_srt_ts(s.start)} --> {_fmt_srt_ts(s.end)}\n{txt}\n")
    if not blocks:
        return "No speech detected; no subtitle file created."
    dst.write_text("\n".join(blocks), encoding="utf-8")
    log("subtitles", output=str(dst), segments=len(blocks))
    return f"OK: {dst.relative_to(C.WORKSPACE)} ({len(blocks)} subtitle segments)"


def burn_subtitles(
    video: str, subtitles: str, output: str, font_size: int = 22, position: str = "bottom"
) -> str:
    """Burn an .srt subtitle file onto a video with clean outline styling.

    Args:
        video: source video path (e.g. input/dms.mp4)
        subtitles: path to .srt file (e.g. output/dms_subs.srt)
        output: NEW plain video filename, e.g. dms_subtitled.mp4
        font_size: subtitle font size (14 to 48)
        position: bottom, center, or top
    """
    align_map = {"bottom": 2, "center": 5, "top": 6}
    if position not in align_map:
        raise ValueError("position must be bottom, center, or top")
    fsize = int(font_size)
    if not 14 <= fsize <= 48:
        raise ValueError("font_size must be between 14 and 48")
    src = _src(video)
    srt = _src(subtitles)
    if srt.suffix.lower() != ".srt":
        raise ValueError("subtitles must be an .srt file")
    dst = out_path(output)
    esc = str(srt).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")
    style = f"FontName=DejaVu Sans,FontSize={fsize},PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=1,Alignment={align_map[position]}"
    vf = f"subtitles='{esc}':force_style='{style}'"
    _ff(_inp(src) + ["-vf", vf] + VENC + ["-c:a", "copy", str(dst)])
    return _done(dst)


def create_diagram(title: str, steps: list[str], output: str = "diagram.png", theme: str = "dark") -> str:
    """Create a crisp pictorial step-by-step diagram/equation card in assets/ for overlays.
    Example: title='Combining Like Terms', steps=['ax^2', '+ bx^2', '= (a + b)x^2 = cx^2'].

    Args:
        title: short heading at the top of the card
        steps: list of 1 to 5 step strings shown as connected boxes with arrows
        output: NEW plain .png filename saved in assets/, e.g. math_step1.png
        theme: dark or light
    """
    from PIL import Image, ImageDraw

    if not steps or len(steps) > 5:
        raise ValueError("steps must contain 1 to 5 items")
    if theme not in ("dark", "light"):
        raise ValueError("theme must be dark or light")
    dst = asset_path(output, allowed_exts={".png"})

    W, H = 1280, 720
    if theme == "dark":
        bg, card_bg, border, fg, muted, accent, arrow_col = (
            (15, 23, 42),
            (30, 41, 59),
            (56, 189, 248),
            (248, 250, 252),
            (148, 163, 184),
            (52, 211, 153),
            (56, 189, 248),
        )
    else:
        bg, card_bg, border, fg, muted, accent, arrow_col = (
            (248, 250, 252),
            (255, 255, 255),
            (2, 132, 199),
            (15, 23, 42),
            (100, 116, 139),
            (5, 150, 105),
            (2, 132, 199),
        )

    img = Image.new("RGBA", (W, H), bg + (255,))
    draw = ImageDraw.Draw(img)
    title_font = _load_font(44, bold=True)
    step_font = _load_font(32, bold=True)
    badge_font = _load_font(22, bold=True)

    draw.rectangle([0, 0, W, 10], fill=border)
    draw.text((64, 42), title[:60], font=title_font, fill=fg)
    draw.line([(64, 112), (W - 64, 112)], fill=muted, width=2)

    n = len(steps)
    if n <= 3:
        gap = 56
        card_w = (W - 128 - gap * (n - 1)) // n
        card_h = 380
        top_y = 190
        for i, raw in enumerate(steps):
            x0 = 64 + i * (card_w + gap)
            x1 = x0 + card_w
            is_last = i == n - 1 and n > 1
            outline_col = accent if is_last else border
            draw.rounded_rectangle([x0, top_y, x1, top_y + card_h], radius=24, fill=card_bg, outline=outline_col, width=4)
            draw.text((x0 + 24, top_y + 22), f"STEP {i + 1}", font=badge_font, fill=outline_col)
            wrapped = textwrap.fill(str(raw)[:120], width=max(10, card_w // 22))
            draw.multiline_text((x0 + 24, top_y + 96), wrapped, font=step_font, fill=fg, spacing=10)
            if i < n - 1:
                ax0, ax1, ay = x1 + 8, x1 + gap - 8, top_y + card_h // 2
                draw.line([(ax0, ay), (ax1 - 10, ay)], fill=arrow_col, width=6)
                draw.polygon([(ax1, ay), (ax1 - 14, ay - 10), (ax1 - 14, ay + 10)], fill=arrow_col)
    else:
        row_h = 92
        gap = 20
        top_y = 140
        for i, raw in enumerate(steps):
            y0 = top_y + i * (row_h + gap)
            is_last = i == n - 1
            outline_col = accent if is_last else border
            draw.rounded_rectangle([80, y0, W - 80, y0 + row_h], radius=18, fill=card_bg, outline=outline_col, width=3)
            draw.text((108, y0 + 30), f"{i + 1}.", font=badge_font, fill=outline_col)
            draw.text((156, y0 + 24), str(raw)[:85], font=step_font, fill=fg)
            if i < n - 1:
                cx, ay0, ay1 = W // 2, y0 + row_h + 2, y0 + row_h + gap - 2
                draw.line([(cx, ay0), (cx, ay1 - 6)], fill=arrow_col, width=4)
                draw.polygon([(cx, ay1), (cx - 7, ay1 - 8), (cx + 7, ay1 - 8)], fill=arrow_col)

    img.save(dst, "PNG")
    log("diagram", output=str(dst), title=title, steps=len(steps))
    return f"OK: {dst.relative_to(C.WORKSPACE)} (1280x720)"


def build_shotcut_project(
    main_video: str,
    output: str = "project.mlt",
    overlays: list[dict] | None = None,
    audio_track: str = "",
    audio_volume: float = 0.35,
    title_text: str = "",
    subtitles: str = "",
) -> str:
    """Build an editable Shotcut MLT XML project (.mlt) in output/ for opening in Shotcut.

    Args:
        main_video: base video path (e.g. input/dms.mp4 or output/dms_clean.mp4)
        output: NEW plain .mlt filename in output/, e.g. dms_edit.mlt
        overlays: optional list of dicts like {"file": "assets/diagram.png", "start": 5.0, "end": 12.0, "x": 760, "y": 40, "w": 480, "h": 270}
        audio_track: optional background audio path (e.g. assets/audio_1234.m4a)
        audio_volume: gain for audio_track (0.0 to 2.0)
        title_text: optional persistent title overlay text
        subtitles: optional .srt subtitle path (e.g. output/dms_subs.srt)
    """
    main_p = _src(main_video)
    srt_p = _src(subtitles) if subtitles.strip() else None
    if srt_p is not None and srt_p.suffix.lower() != ".srt":
        raise ValueError("subtitles must be an .srt file")
    dst = out_path(output, allowed_exts={".mlt"})
    main_dur = max(1.0, _duration(main_p))
    main_ts = _fmt_mlt_ts(main_dur)
    vol = float(audio_volume)
    if not 0.0 <= vol <= 2.0:
        raise ValueError("audio_volume must be 0.0 to 2.0")

    def _rel(p: Path) -> str:
        return os.path.relpath(p, C.OUTPUT).replace("\\", "/")

    mlt = ET.Element("mlt", LC_NUMERIC="C", version="7.41.0", title="ClipGuard Shotcut Project", producer="main_bin")
    ET.SubElement(
        mlt,
        "profile",
        description="HD 720p 30 fps",
        width="1280",
        height="720",
        progressive="1",
        sample_aspect_num="1",
        sample_aspect_den="1",
        display_aspect_num="16",
        display_aspect_den="9",
        frame_rate_num="30",
        frame_rate_den="1",
        colorspace="709",
    )

    main_bin = ET.SubElement(mlt, "playlist", id="main_bin")
    ET.SubElement(main_bin, "property", name="xml_retain").text = "1"

    bg = ET.SubElement(mlt, "producer", id="background", **{"in": "00:00:00.000", "out": main_ts})
    ET.SubElement(bg, "property", name="length").text = main_ts
    ET.SubElement(bg, "property", name="resource").text = "color:#000000"
    ET.SubElement(bg, "property", name="mlt_service").text = "color"

    p_main = ET.SubElement(mlt, "producer", id="producer_main", **{"in": "00:00:00.000", "out": main_ts})
    ET.SubElement(p_main, "property", name="length").text = main_ts
    ET.SubElement(p_main, "property", name="resource").text = _rel(main_p)

    pl_v1 = ET.SubElement(mlt, "playlist", id="playlist0")
    ET.SubElement(pl_v1, "property", name="shotcut:video").text = "1"
    ET.SubElement(pl_v1, "property", name="shotcut:name").text = "V1"
    entry_main = ET.SubElement(pl_v1, "entry", producer="producer_main", **{"in": "00:00:00.000", "out": main_ts})
    if title_text.strip():
        flt = ET.SubElement(entry_main, "filter", id="title_overlay")
        ET.SubElement(flt, "property", name="mlt_service").text = "dynamictext"
        ET.SubElement(flt, "property", name="argument").text = title_text.strip()[:120]
        ET.SubElement(flt, "property", name="geometry").text = "40 28 1200 80 1"
        ET.SubElement(flt, "property", name="fgcolour").text = "#ffffffff"
        ET.SubElement(flt, "property", name="olcolour").text = "#ff000000"
        ET.SubElement(flt, "property", name="outline").text = "3"
        ET.SubElement(flt, "property", name="halign").text = "center"

    has_v2 = bool(overlays)
    if has_v2:
        sorted_ov = sorted(overlays, key=lambda o: float(o["start"]))
        pl_v2 = ET.SubElement(mlt, "playlist", id="playlist1")
        ET.SubElement(pl_v2, "property", name="shotcut:video").text = "1"
        ET.SubElement(pl_v2, "property", name="shotcut:name").text = "V2 (Visuals)"
        cursor = 0.0
        for idx, ov in enumerate(sorted_ov):
            ov_p = _src(ov["file"])
            s = max(cursor, float(ov["start"]))
            e = min(main_dur, float(ov["end"]))
            if e <= s:
                continue
            if s > cursor + 0.02:
                ET.SubElement(pl_v2, "blank", length=_fmt_mlt_ts(s - cursor))
            dur_ts = _fmt_mlt_ts(e - s)
            pid = f"producer_ov_{idx}"
            prod = ET.SubElement(mlt, "producer", id=pid, **{"in": "00:00:00.000", "out": dur_ts})
            ET.SubElement(prod, "property", name="length").text = dur_ts
            ET.SubElement(prod, "property", name="resource").text = _rel(ov_p)
            ent = ET.SubElement(pl_v2, "entry", producer=pid, **{"in": "00:00:00.000", "out": dur_ts})
            x, y = int(ov.get("x", 760)), int(ov.get("y", 40))
            w, h = int(ov.get("w", 480)), int(ov.get("h", 270))
            flt = ET.SubElement(ent, "filter", id=f"pos_ov_{idx}")
            ET.SubElement(flt, "property", name="mlt_service").text = "qtblend"
            ET.SubElement(flt, "property", name="rect").text = f"{x} {y} {w} {h} 1"
            cursor = e

    has_a1 = bool(audio_track.strip())
    if has_a1:
        aud_p = _src(audio_track)
        aud_dur = min(main_dur, max(1.0, _duration(aud_p)))
        aud_ts = _fmt_mlt_ts(aud_dur)
        p_aud = ET.SubElement(mlt, "producer", id="producer_audio", **{"in": "00:00:00.000", "out": aud_ts})
        ET.SubElement(p_aud, "property", name="length").text = aud_ts
        ET.SubElement(p_aud, "property", name="resource").text = _rel(aud_p)
        pl_a1 = ET.SubElement(mlt, "playlist", id="playlist2")
        ET.SubElement(pl_a1, "property", name="shotcut:audio").text = "1"
        ET.SubElement(pl_a1, "property", name="shotcut:name").text = "A1 (Music)"
        ent_a = ET.SubElement(pl_a1, "entry", producer="producer_audio", **{"in": "00:00:00.000", "out": aud_ts})
        flt_v = ET.SubElement(ent_a, "filter", id="vol_a1")
        ET.SubElement(flt_v, "property", name="mlt_service").text = "volume"
        db = max(-70.0, 20.0 * math.log10(vol)) if vol > 0 else -70.0
        ET.SubElement(flt_v, "property", name="level").text = f"{db:.1f}"

    tractor = ET.SubElement(mlt, "tractor", id="tractor0", title="Shotcut version 26", **{"in": "00:00:00.000", "out": main_ts})
    ET.SubElement(tractor, "property", name="shotcut").text = "1"
    ET.SubElement(tractor, "track", producer="background")
    ET.SubElement(tractor, "track", producer="playlist0")
    t_idx = 1
    if has_v2:
        t_idx += 1
        ET.SubElement(tractor, "track", producer="playlist1")
        tr = ET.SubElement(tractor, "transition", id="tr_v2_blend")
        ET.SubElement(tr, "property", name="a_track").text = "1"
        ET.SubElement(tr, "property", name="b_track").text = str(t_idx)
        ET.SubElement(tr, "property", name="mlt_service").text = "qtblend"
        ET.SubElement(tr, "property", name="compositing").text = "0"
    if has_a1:
        t_idx += 1
        ET.SubElement(tractor, "track", producer="playlist2", hide="video")
        tr_a = ET.SubElement(tractor, "transition", id="tr_a1_mix")
        ET.SubElement(tr_a, "property", name="a_track").text = "1"
        ET.SubElement(tr_a, "property", name="b_track").text = str(t_idx)
        ET.SubElement(tr_a, "property", name="mlt_service").text = "mix"
        ET.SubElement(tr_a, "property", name="always_active").text = "1"
    if srt_p is not None:
        flt_sub = ET.SubElement(tractor, "filter", id="subtitles_overlay")
        ET.SubElement(flt_sub, "property", name="mlt_service").text = "subtitle"
        ET.SubElement(flt_sub, "property", name="resource").text = _rel(srt_p)
        ET.SubElement(flt_sub, "property", name="geometry").text = "10%/80%:80%x16%:100"
        ET.SubElement(flt_sub, "property", name="size").text = "34"
        ET.SubElement(flt_sub, "property", name="fgcolour").text = "#ffffffff"
        ET.SubElement(flt_sub, "property", name="olcolour").text = "#ff000000"
        ET.SubElement(flt_sub, "property", name="outline").text = "3"
        ET.SubElement(flt_sub, "property", name="halign").text = "centre"
        ET.SubElement(flt_sub, "property", name="valign").text = "bottom"

    ET.indent(mlt, space="  ")
    dst.write_text(ET.tostring(mlt, encoding="unicode", xml_declaration=True) + "\n", encoding="utf-8")
    log("shotcut_project", output=str(dst), overlays=len(overlays or []), audio=bool(has_a1), subtitles=bool(srt_p))
    return f"OK: {dst.relative_to(C.WORKSPACE)} (open this .mlt file in Shotcut)"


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
