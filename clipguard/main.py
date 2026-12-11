import os
from pathlib import Path

from . import config as C
from .llm import client
from .safety import log
from .tools import browser, video

TOOLS = [
    video.list_files,
    video.probe,
    video.trim,
    video.concat,
    video.xfade_concat,
    video.remove_silence,
    video.speed,
    video.add_caption,
    video.overlay_image,
    video.mix_audio,
    video.transcribe,
    video.generate_subtitles,
    video.burn_subtitles,
    video.create_diagram,
    video.build_shotcut_project,
    video.describe_frame,
    browser.search_media,
    browser.web_search,
    browser.open_url,
    browser.read_page,
    browser.find_media,
    browser.click_text,
    browser.screenshot_describe,
    browser.download_media,
]
REGISTRY = {f.__name__: f for f in TOOLS}
SYSTEM = (Path(__file__).parent / "prompts" / "system.md").read_text(encoding="utf-8")


def compact(messages):
    """Shrink old tool outputs so the 8k context does not overflow."""
    for m in messages[1:-8]:
        if isinstance(m, dict) and m.get("role") == "tool" and len(m["content"]) > 300:
            m["content"] = m["content"][:300] + " ...[old output trimmed]"


def run_turn(messages):
    """Run up to MAX_STEPS tool-calling rounds for the latest user message."""
    for _ in range(C.MAX_STEPS):
        compact(messages)
        kwargs = {}
        if C.THINK is not None:
            kwargs["think"] = C.THINK not in ("0", "false", "False")
        resp = client.chat(
            model=C.AGENT_MODEL,
            messages=messages,
            tools=TOOLS,
            options={"num_ctx": C.NUM_CTX, "temperature": 0.2},
            keep_alive="10m",
            **kwargs,
        )
        msg = resp.message
        messages.append(msg)
        if not msg.tool_calls:
            print(f"\nClipGuard: {msg.content}\n")
            return
        for call in msg.tool_calls:
            name, args = call.function.name, dict(call.function.arguments or {})
            print(f"  -> {name}({', '.join(f'{k}={str(v)[:60]!r}' for k, v in args.items())})")
            fn = REGISTRY.get(name)
            if fn is None:
                result = f"ERROR: unknown tool '{name}'"
            else:
                try:
                    result = str(fn(**args))
                except Exception as e:
                    result = f"ERROR: {type(e).__name__}: {e}"
            result = result[: C.MAX_TOOL_RESULT_CHARS]
            log("tool", name=name, args=args, result=result[:300])
            messages.append({"role": "tool", "tool_name": name, "content": result})
    print("\nClipGuard: I hit the step limit. Tell me to continue if you want me to keep going.\n")


def main():
    """Start the interactive ClipGuard terminal session."""
    os.makedirs(os.environ.get("HOME", "/tmp/home"), exist_ok=True)
    for d in (C.INPUT, C.ASSETS, C.OUTPUT, C.LOGS):
        d.mkdir(parents=True, exist_ok=True)
    print("ClipGuard ready. Model:", C.AGENT_MODEL)
    print("Put videos in the 'input' folder of your workspace. Type /quit to exit.\n")
    messages = [{"role": "system", "content": SYSTEM}]
    try:
        while True:
            try:
                user = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if user in ("/quit", "/exit"):
                break
            if not user:
                continue
            messages.append({"role": "user", "content": user})
            run_turn(messages)
    finally:
        browser.close()


if __name__ == "__main__":
    main()
