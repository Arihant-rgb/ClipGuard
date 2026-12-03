import ollama

from . import config as C

client = ollama.Client(host=C.OLLAMA_HOST)


def describe(question: str, image_bytes: bytes) -> str:
    """Query the local Ollama vision model about an image."""
    r = client.chat(
        model=C.VISION_MODEL,
        messages=[{"role": "user", "content": question, "images": [image_bytes]}],
        options={"num_ctx": 4096},
        keep_alive="2m",
    )
    return r.message.content
