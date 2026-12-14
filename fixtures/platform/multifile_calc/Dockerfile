FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends build-essential strace git python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /workspace
