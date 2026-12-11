# ClipGuard

A fully local, sandboxed AI video editor. Give it a video, tell it what you want in plain English, and it edits with FFmpeg, browses the web inside a locked-down container, safely downloads memes / clips / images / audio, and uses them in your edit. The only AI is your own Ollama model. No cloud, no API keys.

## Features
- Edit by chat: trim, join, smooth `xfade` transitions, remove silences, speed, captions, stickers, background music
- Transcribe speech locally (Whisper), generate `.srt` subtitles, and burn styled subtitles onto video
- Generate custom pictorial step-by-step diagram cards (`create_diagram`) for math/explainer overlays
- Export editable multi-track **Shotcut (`.mlt`)** project files (`build_shotcut_project`) with relative workspace paths
- Search & browse safely from inside a sandbox (`search_media` via Wikimedia Commons, Openverse, and Internet Archive + Playwright browser)
- Safe downloads: you approve each file, it is scanned (ClamAV), validated, re-encoded, and cleaned
- Cannot access anything on your computer except one workspace folder
- Everything is logged; everything is free and open source

## Requirements
- Windows 10/11 (Linux and Mac also work), NVIDIA GPU with 8 GB+ VRAM recommended
- 16 GB RAM, ~25 GB free disk
- [Ollama](https://ollama.com), [Docker Desktop](https://www.docker.com/products/docker-desktop/) (or Podman)

## Install
1. Install Ollama and pull the models:
   ```
   ollama pull qwen3:8b
   ollama pull qwen2.5vl:7b
   ```
2. (Windows) Limit WSL memory: create `C:\Users\<you>\.wslconfig`
   ```
   [wsl2]
   memory=6GB
   processors=8
   ```
   then run `wsl --shutdown` and restart Docker Desktop.
3. Build the sandbox image (a few minutes; downloads Chromium, Whisper model, virus signatures):
   ```
   git clone https://github.com/Arihant-rgb/ClipGuard.git clipguard
   cd clipguard
   docker build -t clipguard .
   ```

## Use
1. Copy your video into `C:\Users\<you>\ai-workspace\input\`.
2. Start it: `./run.ps1` (Windows) or `./run.sh` (Linux/Mac).
3. Talk to it:
   ```
   You: remove the silent parts of input/lecture.mp4 and save it as lecture_clean.mp4
   You: find a free funny cat video on Pexels under 20 seconds and add it to the end of my video
   You: add the caption "WAIT FOR IT" at the top
   ```
4. Results appear in `ai-workspace\output\`. Downloaded media is in `ai-workspace\assets\`. Logs are in `ai-workspace\logs\actions.jsonl`.
5. **Optional Shotcut Live Preview:** Open a second PowerShell window and run `./watch_shotcut.ps1` (or `./watch_shotcut.ps1 -Replace` for single-window reload). Whenever ClipGuard generates a `.mlt` project in `output\`, Shotcut opens it automatically while the AI stays safely inside Docker.

When it wants to download a file or visit a new website it will ask `Allow? [y/N]`.
Read the URL before you press `y`.

## How the safety works
- Runs in a Docker container: non-root, read-only filesystem, no capabilities, CPU/RAM limits, only `~/ai-workspace` mounted.
- The AI has no shell, only fixed tools. All file paths are confined to the workspace.
- Internal/private network addresses are blocked. New domains need your approval.
- Browser downloads are disabled. Files only come in via `download_media`: size cap, content-type check, extension allowlist, container-format allowlist, ClamAV scan, full re-encode (metadata stripped), then the original is deleted. Quarantine lives in RAM only.
- Web text is treated as untrusted data (prompt-injection defense).
No sandbox is perfect: keep the image updated (`docker build --no-cache -t clipguard .` weekly).

## Configuration (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `AGENT_MODEL` | `qwen3:8b` | Main Ollama model (must support tools) |
| `VISION_MODEL` | `qwen2.5vl:7b` | Vision model for screenshots/frames |
| `NUM_CTX` | `8192` | Context window |
| `THINK` | unset | `0` disables Qwen thinking (faster) |
| `USE_NVENC` | unset | `1` for GPU video encoding (needs `--gpus all`) |

Other settings (allowed domains, size limit, allowed file types) are in `clipguard/config.py`.

## Troubleshooting
- **Cannot connect to Ollama:** check `ollama list` on the host. If the container cannot reach `host.docker.internal:11434`, set `OLLAMA_HOST=0.0.0.0` for Ollama, restart it, and add a firewall rule so only local traffic can reach port 11434.
- **Slow / out of memory:** use `qwen3:4b`, lower `NUM_CTX` to 4096, close other apps, check `.wslconfig`.
- **Browser crashes:** the run scripts set `--shm-size 1g`; raise it if pages are heavy.
- **A good file is rejected with "format not allowed":** add its ffprobe `format_name` to `ALLOWED_FORMATS`.
- **DuckDuckGo returns nothing:** it may be rate-limiting; wait or ask the agent to open a site directly.
- **Model calls the wrong tool:** small models make mistakes. Be specific, give file names, split big jobs.

## Limitations
- Small local models are weaker than cloud models at open-ended browsing. Keep tasks concrete.
- Antivirus cannot catch everything; re-encoding and the container are the main protection.
- You are responsible for the copyright/licensing of what you download and publish.

## License
MIT
