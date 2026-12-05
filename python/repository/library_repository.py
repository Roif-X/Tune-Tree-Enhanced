"""
Music Library 数据访问层
封装所有与 music_libraries 表相关的 SQL 操作
"""

import os
import time
from pathlib import Path
from models.db import get_db

# 首次启动时自动登记的音乐库目录：Docker 镜像里就是挂载点 /app/music
DEFAULT_LIBRARY_ENV = "TUNE_TREE_DEFAULT_LIBRARY"
DEFAULT_LIBRARY_PATH = "/app/music"


class LibraryNotConfigured(Exception):
    """当前音乐库未配置可用路径（无音乐库，或 path 为空/不存在/不是目录）。"""


def get_library_root() -> Path | None:
    """返回当前音乐库根目录 Path；不可用时返回 None。

    不可用包含三种情况：
    - 完全没有音乐库（get_current_library_path() 返回 None）
    - 库存在但 path 为空串（needs_config=1 的库里 path=""）
    - path 指向的位置不存在、或不是目录
    """
    raw = get_current_library_path()
    if raw is None or not str(raw).strip():
        return None
    try:
        root = Path(str(raw))
        if not root.is_dir():
            return None
    except OSError:
        return None
    return root


def require_library_root() -> Path:
    """返回当前音乐库根目录 Path；不可用时抛出 LibraryNotConfigured。

    注意：绝不能回退成 ``Path("")``——那会解析为进程工作目录（即应用源码目录），
    使源码目录被当成音乐库根，从而可被 ``/api/files/download?path=.env`` 读取到 .env。
    """
    root = get_library_root()
    if root is None:
        raise LibraryNotConfigured(
            "当前音乐库未配置可用路径（无音乐库，或路径为空/不存在/不是目录）"
        )
    return root


def get_all_libraries():
    db = get_db()
    return db.execute(
        "SELECT * FROM music_libraries ORDER BY is_default DESC, name COLLATE NOCASE"
    ).fetchall()


def get_library_by_id(library_id: int):
    db = get_db()
    return db.execute(
        "SELECT * FROM music_libraries WHERE id=?", (library_id,)
    ).fetchone()


def get_default_library():
    db = get_db()
    return db.execute(
        "SELECT * FROM music_libraries WHERE is_default=1 LIMIT 1"
    ).fetchone()


def get_current_library_id() -> int | None:
    lib_id = get_scan_meta_value("current_library_id")
    if lib_id:
        lib = get_library_by_id(int(lib_id))
        if lib:
            return int(lib_id)
    default = get_default_library()
    if default:
        return default["id"]
    libs = get_all_libraries()
    return libs[0]["id"] if libs else None


def get_current_library():
    lib_id = get_current_library_id()
    if lib_id:
        return get_library_by_id(lib_id)
    return None


def get_current_library_path() -> str | None:
    lib = get_current_library()
    return lib["path"] if lib else None


def set_current_library_id(library_id: int):
    db = get_db()
    db.execute(
        "INSERT OR REPLACE INTO scan_meta (key, value) VALUES (?, ?)",
        ("current_library_id", str(library_id)),
    )
    db.commit()


def insert_library(
    name: str, path: str, is_default: int = 0, needs_config: int = 0
) -> int:
    db = get_db()
    now = time.time()
    cursor = db.execute(
        "INSERT INTO music_libraries (name, path, is_default, needs_config, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (name, path, is_default, needs_config, now, now),
    )
    db.commit()
    return cursor.lastrowid


def update_library(library_id: int, **fields):
    if not fields:
        return
    allowed_keys = {"name", "path", "is_default", "needs_config", "updated_at"}
    allowed = {k: v for k, v in fields.items() if k in allowed_keys}
    if not allowed:
        return
    allowed["updated_at"] = time.time()
    db = get_db()
    set_clause = ", ".join(f"{k}=?" for k in allowed)
    values = list(allowed.values()) + [library_id]
    db.execute(f"UPDATE music_libraries SET {set_clause} WHERE id=?", values)
    db.commit()


def delete_library(library_id: int):
    db = get_db()
    db.execute("DELETE FROM tracks WHERE library_id=?", (library_id,))
    db.execute("DELETE FROM albums WHERE library_id=?", (library_id,))
    db.execute("DELETE FROM artists WHERE library_id=?", (library_id,))
    db.execute("DELETE FROM music_libraries WHERE id=?", (library_id,))
    current_id = get_current_library_id()
    if current_id == library_id:
        db.execute("DELETE FROM scan_meta WHERE key='current_library_id'")
    db.commit()


def ensure_default_library(default_path: str | None = None) -> int | None:
    """首次启动时把默认目录登记为音乐库，返回新库 id；未登记时返回 None。

    只在「数据库里一个音乐库都没有」且「该目录确实存在」时动作：
    Docker 部署下 compose 已把音乐目录挂到 /app/music，容器起来即可用；
    本地开发时 /app/music 不存在，什么也不做，仍由用户在界面里添加。
    """
    if get_all_libraries():
        return None
    raw = (default_path or os.environ.get(DEFAULT_LIBRARY_ENV) or DEFAULT_LIBRARY_PATH).strip()
    if not raw or not os.path.isdir(raw):
        return None
    lib_id = insert_library("音乐库", raw, is_default=1, needs_config=0)
    set_current_library_id(lib_id)
    return lib_id


def get_scan_meta_value(key: str):
    db = get_db()
    row = db.execute("SELECT value FROM scan_meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None
