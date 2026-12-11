FROM node:22-alpine AS web-builder
WORKDIR /src/web
COPY web/package.json web/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /opt/toolchain

# 安装控制平面调度项目容器所需的最小 Docker CLI 与 Git
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates git docker.io \
    && rm -rf /var/lib/apt/lists/*

COPY apps/toolchain-platform /opt/toolchain/apps/toolchain-platform
COPY services /opt/toolchain/services
COPY --from=web-builder /src/web/dist /opt/toolchain/web/dist

RUN pip install --no-cache-dir /opt/toolchain/apps/toolchain-platform

ENV TOOLCHAIN_DATA_DIR=/var/lib/toolchain-platform
ENV TOOLCHAIN_LOCAL_IMPORT_ROOT=/imports
ENV TOOLCHAIN_WEB_DIST_DIR=/opt/toolchain/web/dist
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "toolchain_platform.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
