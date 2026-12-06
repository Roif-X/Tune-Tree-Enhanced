"""封面落盘策略与曲库目录结构检测。

封面有两种落盘位置：音频文件的内嵌标签，和专辑目录下的 cover.jpg。
「打散的单曲」场景（很多歌直接堆在音乐库根目录）里，目录封面会被同目录
的其他专辑互相覆盖，所以：
  * 默认只写内嵌；
  * 选「目录封面」时先检查目录结构，发现曲目直接躺在音乐库根目录就判定
    结构不规范，本次刮削/刷洗不拉取也不写入封面，只处理其他元数据。
"""

import logging
import os
from pathlib import Path

from models.db import get_db
from repository.library_repository import get_current_library_id, get_library_root
from repository.settings_repository import COVER_MODES, COVER_MODE_DEFAULT

logger = logging.getLogger("tunetree")

ALBUM_COVER_FILENAME = "cover.jpg"

MODE_LABELS = {
    "embed": "内嵌",
    "folder": "目录封面",
    "both": "同时",
}


def cover_mode(settings: dict) -> str:
    """从设置里取封面模式，兼容缺字段的旧配置。"""
    value = ((settings or {}).get("cover") or {}).get("cover_mode")
    value = str(value or "").strip().lower()
    return value if value in COVER_MODES else COVER_MODE_DEFAULT


def write_targets(mode: str) -> tuple[bool, bool]:
    """返回 (写目录 cover.jpg, 写内嵌标签)。"""
    mode = mode if mode in COVER_MODES else COVER_MODE_DEFAULT
    return mode in ("folder", "both"), mode in ("embed", "both")


def structure_report(library_id: int | None = None) -> dict:
    """检测曲库目录结构：曲目是否直接放在音乐库根目录下。

    根目录是「音乐库根」（Docker 下通常是 /app/music，或用户自己选的目录），
    不是程序的安装目录。
    """
    library_id = library_id if library_id is not None else get_current_library_id()
    root = get_library_root()
    report = {
        "root": str(root) if root else "",
        "checked": 0,
        "bad": 0,
        "ok": True,
        "samples": [],
    }
    if root is None:
        report["ok"] = False
        report["reason"] = "尚未设置音乐库目录"
        return report

    root_str = os.path.normcase(os.path.abspath(str(root)))
    params = []
    sql = "SELECT id, path, title, artist, album FROM tracks"
    if library_id is not None:
        sql += " WHERE library_id=?"
        params.append(library_id)
    rows = get_db().execute(sql, params).fetchall()

    bad = []
    for row in rows:
        path = row["path"] or ""
        if not path:
            continue
        report["checked"] += 1
        parent = os.path.normcase(os.path.abspath(os.path.dirname(path)))
        if parent == root_str:
            bad.append(
                {
                    "id": row["id"],
                    "path": path,
                    "title": row["title"] or os.path.basename(path),
                    "artist": row["artist"] or "",
                    "album": row["album"] or "",
                }
            )

    report["bad"] = len(bad)
    report["samples"] = bad[:5]
    report["ok"] = len(bad) == 0
    if bad:
        report["reason"] = (
            f"{len(bad)} 首曲目直接放在音乐库根目录，缺少「歌手/专辑」父文件夹"
        )
    return report


def cover_blocked(settings: dict, library_id: int | None = None) -> dict | None:
    """目录封面模式 + 结构不规范时，返回禁用封面的说明；否则返回 None。"""
    if cover_mode(settings) != "folder":
        return None
    report = structure_report(library_id)
    if report["ok"]:
        return None
    return {
        "mode": "folder",
        "bad": report["bad"],
        "root": report["root"],
        "reason": report.get("reason") or "目录结构不规范",
    }


def album_dir_for_track(track_path: str) -> Path | None:
    parent = Path(track_path).parent
    return parent if parent.is_dir() else None


def write_folder_cover(directory: Path | None, data: bytes) -> Path | None:
    """把封面写到专辑目录的 cover.jpg；目录不存在时不动手。"""
    if directory is None or not data:
        return None
    target = Path(directory) / ALBUM_COVER_FILENAME
    try:
        if target.is_file() and target.read_bytes() == data:
            return None
        target.write_bytes(data)
        return target
    except OSError:
        logger.warning("写入目录封面失败: %s", target, exc_info=True)
        return None