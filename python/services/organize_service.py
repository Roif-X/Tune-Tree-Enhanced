"""曲库目录结构整理。

刷洗/刮削把标签补齐之后，散落在音乐库根目录的单曲可以按标签归位到
「歌手 / 专辑 / 曲目」三级目录。这里只做两件事：
  1) 预览：算清楚哪些曲目缺专辑父目录、会落到哪个目录；
  2) 执行：先保证 artists/albums 记录存在并回填 tracks.artist_id/album_id，
     再复用 format_service 的真实文件移动（含冲突检测与写库失败回滚）。
"""

import logging
import os
from pathlib import Path

from models.db import get_db
from repository.library_repository import get_current_library_id, get_library_root
from repository.track_repository import commit
from services.format_service import execute_format
from services.scan_service import _ensure_album_local, _ensure_artist_local
from utils.formatting import safe_dirname

logger = logging.getLogger("tunetree")

UNKNOWN_ARTIST = "未知艺术家"
UNKNOWN_ALBUM = "未知专辑"


def _root_level_rows(library_id: int | None = None):
    root = get_library_root()
    if root is None:
        return None, []
    root_str = os.path.normcase(os.path.abspath(str(root)))
    params = []
    sql = (
        "SELECT id, path, title, artist, album, album_artist, year,"
        " artist_id, album_id FROM tracks"
    )
    if library_id is not None:
        sql += " WHERE library_id=?"
        params.append(library_id)
    rows = get_db().execute(sql, params).fetchall()
    bad = []
    for row in rows:
        path = row["path"] or ""
        if not path:
            continue
        parent = os.path.normcase(os.path.abspath(os.path.dirname(path)))
        if parent == root_str:
            bad.append(row)
    return str(root), bad


def plan_structure(library_id: int | None = None) -> dict:
    """预览：哪些曲目会被移动到哪里。"""
    library_id = library_id if library_id is not None else get_current_library_id()
    root, rows = _root_level_rows(library_id)
    plan = {
        "root": root or "",
        "moved_tracks": 0,
        "untagged": 0,
        "groups": [],
        "samples": [],
        "ok": True,
    }
    if root is None:
        plan["ok"] = False
        plan["reason"] = "尚未设置音乐库目录"
        return plan

    groups: dict[tuple[str, str], dict] = {}
    for row in rows:
        artist = (row["artist"] or row["album_artist"] or "").strip()
        album = (row["album"] or "").strip()
        if not artist or not album:
            plan["untagged"] += 1
            plan["samples"].append(
                {
                    "id": row["id"],
                    "title": row["title"] or os.path.basename(row["path"]),
                    "artist": artist,
                    "album": album,
                    "status": "untagged",
                    "target": "",
                }
            )
            continue
        key = (artist, album)
        group = groups.setdefault(
            key,
            {
                "artist": artist,
                "album": album,
                "artist_dir": safe_dirname(artist),
                "album_dir": safe_dirname(album),
                "tracks": [],
            },
        )
        group["tracks"].append(row["id"])

    for group in groups.values():
        group["count"] = len(group["tracks"])
        group["dir"] = f"{group['artist_dir']}/{group['album_dir']}"
        plan["moved_tracks"] += group["count"]
        for track_id in group["tracks"]:
            if len(plan["samples"]) >= 12:
                break
            plan["samples"].append(
                {
                    "id": track_id,
                    "status": "move",
                    "target": group["dir"],
                }
            )
        plan["groups"].append(
            {
                "artist": group["artist"],
                "album": group["album"],
                "dir": group["dir"],
                "count": group["count"],
                "track_ids": group["tracks"],
            }
        )

    plan["groups"].sort(key=lambda g: (-g["count"], g["dir"]))
    plan["total"] = len(rows)
    plan["group_count"] = len(plan["groups"])
    plan["ok"] = len(rows) == 0
    if rows:
        plan["reason"] = (
            f"{len(rows)} 首曲目在音乐库根目录，其中 {plan['moved_tracks']} 首可归位到"
            f" {plan['group_count']} 个专辑目录"
        )
        if plan["untagged"]:
            plan["reason"] += f"，{plan['untagged']} 首缺歌手/专辑标签需先刮削"
    return plan


def organize_structure(library_id: int | None = None, job=None) -> dict:
    """执行整理：建目录、回填 DB 归属、真实移动文件。"""
    library_id = library_id if library_id is not None else get_current_library_id()
    plan = plan_structure(library_id)
    result = {
        "moved": 0,
        "skipped": 0,
        "failed": 0,
        "groups": len(plan.get("groups") or []),
        "untagged": plan.get("untagged", 0),
    }
    if not plan.get("ok") and plan.get("reason"):
        if job:
            job.log(plan["reason"], level="warning")
    groups = plan.get("groups") or []
    if job:
        job.set_total(len(groups))

    db = get_db()
    for index, group in enumerate(groups, start=1):
        if job is not None and job.cancel_event.is_set():
            break
        artist = group["artist"]
        album = group["album"]
        track_ids = group["track_ids"]
        try:
            artist_id = _ensure_artist_local(db, artist, library_id)
            album_id = _ensure_album_local(db, album, artist_id, library_id=library_id)
            # 归位前先把归属写进库：否则整理后仍是「未归属专辑」，
            # 下次扫描又会重新算成孤儿。
            db.execute(
                "UPDATE tracks SET artist_id=?, album_id=? WHERE id IN ({})".format(
                    ",".join("?" * len(track_ids))
                ),
                [artist_id, album_id, *track_ids],
            )
            commit()

            moved = execute_format(
                artist, track_ids=track_ids, library_id=library_id
            )
            result["moved"] += moved.get("moved", 0)
            result["skipped"] += moved.get("skipped", 0)
            result["failed"] += moved.get("errors", 0)
            if job:
                job.bump("succeeded", moved.get("moved", 0) or 0)
                job.log(
                    f"[{index}/{len(groups)}] {artist} - {album}："
                    f"移动 {moved.get('moved', 0)} 首，跳过 {moved.get('skipped', 0)} 首"
                )
        except Exception as exc:  # noqa: BLE001
            logger.exception("目录整理失败：%s - %s", artist, album)
            result["failed"] += len(track_ids)
            if job:
                job.bump("failed")
                job.log(f"整理失败：{artist} - {album}：{exc}", level="error")
        finally:
            if job:
                job.bump("processed")

    if job is not None:
        job.detail["organize_result"] = result
        summary = (
            f"目录整理完成：移动 {result['moved']} 首，跳过 {result['skipped']} 首，"
            f"失败 {result['failed']} 首"
        )
        if result["untagged"]:
            summary += f"；{result['untagged']} 首缺标签未处理"
        job.set_message(summary)
    return result


def album_cover_targets(library_id: int | None = None) -> list[str]:
    """整理后可用于补目录封面的专辑目录（供提示文案使用）。"""
    plan = plan_structure(library_id)
    return [str(Path(plan["root"]) / g["dir"]) for g in plan.get("groups") or []]