#!/usr/bin/env bash
WS="$HOME/ai-workspace"
mkdir -p "$WS"/{input,assets,output,logs}
docker run --rm -it --name clipguard \
  --read-only --tmpfs /tmp:rw,size=2g \
  --cap-drop=ALL --security-opt no-new-privileges \
  --pids-limit 512 --memory 5g --cpus 6 --shm-size 1g \
  --add-host=host.docker.internal:host-gateway \
  -v "$WS:/workspace" \
  -e OLLAMA_HOST=http://host.docker.internal:11434 \
  clipguard
