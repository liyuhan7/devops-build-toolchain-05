FROM node:22-alpine AS web-builder
ARG NPM_REGISTRY=
WORKDIR /src/web
COPY web/package.json web/package-lock.json* ./
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && (npm ci --no-audit --no-fund || npm install --no-audit --no-fund)
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-trixie AS runtime
ARG APT_MIRROR=
ARG PIP_INDEX_URL=
WORKDIR /opt/toolchain

# 控制平面通过宿主 Docker Socket 调度容器，只需客户端和构建插件
RUN if [ -n "$APT_MIRROR" ]; then \
      for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do \
        [ -f "$f" ] && sed -i -E "s|https?://deb\\.debian\\.org/debian|${APT_MIRROR}/debian|g; s|https?://security\\.debian\\.org/debian-security|${APT_MIRROR}/debian-security|g" "$f" || true; \
      done; \
    fi \
    && apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates git docker-cli docker-buildx \
    && docker --version && docker buildx version \
    && rm -rf /var/lib/apt/lists/*

COPY apps/toolchain-platform /opt/toolchain/apps/toolchain-platform
COPY services /opt/toolchain/services
COPY --from=web-builder /src/web/dist /opt/toolchain/web/dist

RUN if [ -n "$PIP_INDEX_URL" ]; then \
      pip install --no-cache-dir -i "$PIP_INDEX_URL" /opt/toolchain/apps/toolchain-platform; \
    else \
      pip install --no-cache-dir /opt/toolchain/apps/toolchain-platform; \
    fi

ENV TOOLCHAIN_DATA_DIR=/var/lib/toolchain-platform
ENV TOOLCHAIN_LOCAL_IMPORT_ROOT=/imports
ENV TOOLCHAIN_WEB_DIST_DIR=/opt/toolchain/web/dist
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "toolchain_platform.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
