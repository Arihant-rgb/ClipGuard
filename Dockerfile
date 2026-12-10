FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HF_HOME=/opt/hf

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg clamav fonts-dejavu-core ca-certificates libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Virus signatures baked into the image. Build FAILS if the update fails (no silent "no signatures").
# Rebuild weekly (docker build --no-cache) to refresh signatures and security patches.
RUN freshclam && ls /var/lib/clamav/

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && playwright install --with-deps chromium \
    && python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')" \
    && chmod -R a+rX /ms-playwright /opt/hf

# From here on there is no model/network download at runtime for Whisper.
ENV HF_HUB_OFFLINE=1

RUN useradd -m -u 10001 agent && mkdir -p /workspace && chown agent /workspace
COPY clipguard /app/clipguard
WORKDIR /app
USER agent
ENV HOME=/tmp/home
CMD ["python", "-m", "clipguard.main"]
