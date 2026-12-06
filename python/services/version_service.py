"""
版本信息

镜像构建时由 GitHub Actions 通过 build-arg 注入 APP_VERSION / BUILD_TIME，
运行时只读取这两个常量，不做网络查询：
- 容器里没有 .git，所以「运行时读 tag」不可行，只能在构建期烘焙。
- 本地跑源码时没有注入，回退到 `git describe --tags --match v*`，
  并加 `-dev` 后缀，避免和镜像版本混淆。
"""

import logging
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

logger = logging.getLogger("tunetree")

# python/services/version_service.py -> python/
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _git_binary() -> str:
    """找 git：容器里没有也不影响（镜像走环境变量），本地开发常见于 GitHub Desktop 内置。"""
    found = shutil.which("git")
    if found:
        return found
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or "") / "GitHubDesktop"
        for candidate in sorted(base.glob("app-*/resources/app/git/cmd/git.exe"), reverse=True):
            return str(candidate)
    for candidate in ("/usr/bin/git", "/usr/local/bin/git"):
        if Path(candidate).exists():
            return candidate
    return ""


def _run_git(*args: str) -> str:
    git = _git_binary()
    if not git:
        return ""
    try:
        result = subprocess.run(
            [git, "-C", str(PROJECT_ROOT), *args],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def _local_tag() -> str:
    tag = _run_git("describe", "--tags", "--abbrev=0", "--match", "v*")
    if tag:
        return tag
    # 没有 tag 的浅克隆/开发副本
    return ""


def _local_build_time() -> str:
    stamp = _run_git("log", "-1", "--format=%cI")
    if not stamp:
        return ""
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return ""
    return moment.strftime("%Y-%m-%d %H:%M")


def version_info() -> dict:
    """返回 {version, build_time, source}。"""
    env_version = (os.environ.get("APP_VERSION") or "").strip()
    env_build = (os.environ.get("BUILD_TIME") or "").strip()

    if env_version:
        # 镜像：构建期注入，原样展示（tag 形如 v1.0.8，手动构建形如 dev-49a1ccc）
        version = env_version
        source = "image"
    else:
        tag = _local_tag()
        version = f"{tag}-dev" if tag else "dev"
        source = "source"

    build_time = env_build or _local_build_time()
    if build_time.endswith("Z"):
        try:
            build_time = (
                datetime.fromisoformat(build_time.replace("Z", "+00:00"))
                .astimezone()
                .strftime("%Y-%m-%d %H:%M")
            )
        except ValueError:
            pass

    return {
        "version": version,
        "build_time": build_time or "未知",
        "source": source,
    }