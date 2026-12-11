"""构建期软件源适配策略（仅作用于 Analyzer Overlay 或专用构建副本，不改原 Dockerfile）。"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from urllib.parse import urlparse


@dataclass(frozen=True)
class MirrorPolicy:
    apt_mirror: str | None = None
    apk_mirror: str | None = None

    @classmethod
    def from_env(cls) -> "MirrorPolicy":
        apt = os.environ.get("APT_MIRROR", "").strip() or None
        apk = os.environ.get("APK_MIRROR", "").strip() or None
        return cls(apt_mirror=apt, apk_mirror=apk)

    def digest(self) -> str:
        payload = json.dumps(
            {"apt_mirror": self.apt_mirror or "", "apk_mirror": self.apk_mirror or ""},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()[:16]

    def apt_rewrite_snippet(self, distro_id: str) -> str:
        """为 Debian / Ubuntu 生成保留发行版与 codename 的源替换命令。"""
        if not self.apt_mirror:
            return ""
        parsed = urlparse(self.apt_mirror)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"无效的 APT_MIRROR 地址: {self.apt_mirror}")
        mirror_host = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
        lower_id = distro_id.lower()
        if lower_id == "ubuntu":
            return (
                f"for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do "
                f"[ -f \"$f\" ] && sed -i -E 's|https?://(archive|security)\\.ubuntu\\.com/ubuntu|{mirror_host}/ubuntu|g' \"$f\" || true; "
                f"done"
            )
        return (
            f"for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do "
            f"[ -f \"$f\" ] && sed -i -E 's|https?://deb\\.debian\\.org/debian|{mirror_host}/debian|g; "
            f"s|https?://security\\.debian\\.org/debian-security|{mirror_host}/debian-security|g' \"$f\" || true; "
            f"done"
        )

    def apk_rewrite_snippet(self) -> str:
        """为 Alpine 替换仓库镜像主机并严格保留原始分支版本（不切 edge）。"""
        if not self.apk_mirror:
            return ""
        parsed = urlparse(self.apk_mirror)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"无效的 APK_MIRROR 地址: {self.apk_mirror}")
        mirror_base = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
        return (
            f"[ -f /etc/apk/repositories ] && "
            f"sed -i -E 's|https?://dl-cdn\\.alpinelinux\\.org/alpine|{mirror_base}|g' /etc/apk/repositories || true"
        )
