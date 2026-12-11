import os
from pathlib import Path

WORKSPACE = Path(os.environ.get("WORKSPACE", "/workspace")).resolve()
INPUT = WORKSPACE / "input"
ASSETS = WORKSPACE / "assets"
OUTPUT = WORKSPACE / "output"
LOGS = WORKSPACE / "logs"
QUAR = Path("/tmp/quarantine")  # RAM-backed tmpfs: never touches your real disk

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://host.docker.internal:11434")
AGENT_MODEL = os.environ.get("AGENT_MODEL", "qwen3:8b")
VISION_MODEL = os.environ.get("VISION_MODEL", "qwen2.5vl:7b")
THINK = os.environ.get("THINK")  # set to "0" to disable Qwen thinking (faster, less context)
NUM_CTX = int(os.environ.get("NUM_CTX", "8192"))
MAX_STEPS = 25  # tool-call rounds per user message

MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024
MAX_PAGE_CHARS = 4000
MAX_TOOL_RESULT_CHARS = 3500
REENCODE = True  # re-encode every download (strongest sanitizing)
ASK_FOR_NEW_DOMAINS = True
USE_NVENC = os.environ.get("USE_NVENC") == "1"

ALLOWED_EXT = {
    "video": {".mp4", ".mov", ".mkv", ".webm", ".gif"},
    "audio": {".mp3", ".wav", ".m4a", ".ogg", ".flac"},
    "image": {".png", ".jpg", ".jpeg", ".webp"},  # NO svg/html: they can carry scripts
}
ALL_EXT = set().union(*ALLOWED_EXT.values())
PROJECT_OUT_EXT = ALL_EXT | {".srt", ".mlt"}

CONTENT_TYPE_EXT = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
    "image/gif": ".gif",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".m4a",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}

# ffprobe "format_name" values we accept. Anything else (hls, concat, sdp, ...) is rejected.
# Tune this list after testing real files.
ALLOWED_FORMATS = {
    "mov,mp4,m4a,3gp,3g2,mj2",
    "matroska,webm",
    "gif",
    "png_pipe",
    "jpeg_pipe",
    "webp_pipe",
    "image2",
    "mjpeg",
    "mp3",
    "wav",
    "ogg",
    "flac",
    "aac",
}

# Domains that never prompt. Prefer sources with clear licenses.
SEED_DOMAINS = [
    "duckduckgo.com",
    "openverse.org",
    "pexels.com",
    "pixabay.com",
    "unsplash.com",
    "wikimedia.org",
    "wikipedia.org",
    "archive.org",
    "freesound.org",
    "jamendo.com",
    "giphy.com",
    "tenor.com",
    "imgur.com",  # user-submitted content: often copyrighted, check before publishing
]
