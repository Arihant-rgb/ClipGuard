$ws = "$HOME\ai-workspace"
New-Item -ItemType Directory -Force "$ws\input","$ws\assets","$ws\output","$ws\logs" | Out-Null

docker run --rm -it `
  --name clipguard `
  --read-only `
  --tmpfs /tmp:rw,size=2g `
  --cap-drop=ALL `
  --security-opt no-new-privileges `
  --pids-limit 512 `
  --memory 5g --cpus 6 `
  --shm-size 1g `
  -v "${ws}:/workspace" `
  -e OLLAMA_HOST=http://host.docker.internal:11434 `
  clipguard
# Optional GPU encode: add  --gpus all  and  -e USE_NVENC=1  (check ffmpeg -encoders | grep nvenc first)
