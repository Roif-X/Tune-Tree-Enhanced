"""
曲库洞察查询

为「音乐库元数据概况」「曲库预览」两个页面提供聚合数据。
封面质量（边长/体积）需要读取图片文件头，这里按 (路径, 修改时间, 体积)
做进程内缓存，并用线程池并行读取，避免每次刷新都重复解码。
"""

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from models.db import get_db
from repository.library_repository import get_library_root
from services.cover_service import inspect_image

logger = logging.getLogger("tunetree")

ALBUM_COVER_FILENAME = "cover.jpg"

_cover_cache: dict[tuple, dict] = {}
_cache_lock = threading.Lock()


def _album_cover_path(row, root: Path | None) -> Path | None:
    """定位专辑封面文件。

    依次尝试：数据库记录的 cover_path → 曲目实际所在目录 → 按目录约定推断。
    曲目实际目录是未整理（没有按 {艺术家}/{专辑} 落盘）的库唯一可靠的依据：
    以前只按 artist_dir/album_dir 拼路径，一旦这两个字段和磁盘不一致
    （例如多艺术家目录名超长、或库是原样平铺的），封面就永远找不到，
    拼出来的超长路径还会让 is_file() 抛 OSError 把整个接口打成 500。
    """
    cover_path = row["cover_path"] if "cover_path" in row.keys() else None
    if cover_path and os.path.isfile(cover_path):
        return Path(cover_path)

    keys = row.keys()
    sample = row["sample_track_path"] if "sample_track_path" in keys else None
    if sample:
        try:
            candidate = Path(sample).parent / ALBUM_COVER_FILENAME
            if candidate.is_file():
                return candidate
        except (OSError, ValueError):
            pass

    if root is None:
        return None
    artist_dir = row["artist_dir"] if "artist_dir" in keys else None
    album_dir = row["dir_name"]
    if not artist_dir or not album_dir:
        return None
    try:
        candidate = Path(root) / artist_dir / album_dir / ALBUM_COVER_FILENAME
        return candidate if candidate.is_file() else None
    except (OSError, ValueError):
        # 目录名超长（ENAMETOOLONG）等文件系统错误：当作没有封面，
        # 不能因为一个坏路径让整个概况/曲库预览 500。
        return None


def cover_info(path: Path | None) -> dict:
    """读取封面文件的边长与体积（带缓存）。"""
    if path is None:
        return {"exists": False, "side": 0, "kb": 0, "square": False, "mtime": 0}
    try:
        stat = path.stat()
    except OSError:
        return {"exists": False, "side": 0, "kb": 0, "square": False, "mtime": 0}

    key = (str(path), int(stat.st_mtime), stat.st_size)
    with _cache_lock:
        cached = _cover_cache.get(key)
    if cached is not None:
        return cached

    info = {"exists": True, "side": 0, "kb": round(stat.st_size / 1024, 1),
            "square": False, "mtime": int(stat.st_mtime)}
    try:
        with open(path, "rb") as fh:
            head = fh.read(512 * 1024)
        parsed = inspect_image(head)
        if parsed.get("width"):
            info["side"] = int(parsed["width"])
            info["square"] = 0.9 <= parsed["width"] / max(1, parsed["height"]) <= 1.1
    except OSError:
        pass

    with _cache_lock:
        if len(_cover_cache) > 20000:
            _cover_cache.clear()
        _cover_cache[key] = info
    return info


def _album_rows(library_id: int | None) -> list:
    sql = """
        SELECT al.id, al.title, al.dir_name, al.year, al.cover_path,
               al.updated_at,
               ar.id AS artist_id, ar.name AS artist_name, ar.dir_name AS artist_dir,
               COUNT(t.id) AS track_count,
               COALESCE(SUM(t.size), 0) AS total_size,
               COALESCE(SUM(CASE WHEN t.has_lyrics=1 THEN 1 ELSE 0 END), 0) AS lyrics_count,
               COALESCE(SUM(CASE WHEN t.has_cover=1 THEN 1 ELSE 0 END), 0) AS track_cover_count,
               COALESCE(SUM(CASE WHEN t.pending=1 THEN 1 ELSE 0 END), 0) AS pending_count,
               COALESCE(SUM(CASE WHEN t.scrape_failed=1 THEN 1 ELSE 0 END), 0) AS failed_count,
               COALESCE(SUM(CASE WHEN t.ext='flac' THEN 1 ELSE 0 END), 0) AS flac_count,
               COALESCE(SUM(CASE WHEN t.ext='mp3' THEN 1 ELSE 0 END), 0) AS mp3_count,
               COALESCE(SUM(CASE WHEN t.ext='m4a' THEN 1 ELSE 0 END), 0) AS m4a_count,
               COALESCE(AVG(NULLIF(t.bitrate, 0)), 0) AS avg_bitrate,
               COALESCE(SUM(CASE WHEN t.title IS NULL OR TRIM(t.title)=''
                                   OR t.artist IS NULL OR TRIM(t.artist)='' THEN 1 ELSE 0 END), 0)
                   AS broken_count,
               (SELECT t2.path FROM tracks t2 WHERE t2.album_id = al.id
                 ORDER BY t2.id LIMIT 1) AS sample_track_path
        FROM albums al
        LEFT JOIN artists ar ON ar.id = al.artist_id
        LEFT JOIN tracks t ON t.album_id = al.id
    """
    params = []
    if library_id is not None:
        sql += " WHERE al.library_id=?"
        params.append(library_id)
    sql += " GROUP BY al.id"
    return get_db().execute(sql, params).fetchall()


def _decorate_albums(rows, root: Path | None) -> list[dict]:
    paths = [_album_cover_path(row, root) for row in rows]
    with ThreadPoolExecutor(max_workers=8) as executor:
        infos = list(executor.map(cover_info, paths))

    items = []
    for row, path, info in zip(rows, paths, infos):
        track_count = row["track_count"] or 0
        # 「已有封面」以标签内嵌封面为准：目录里放着一张 cover.jpg，
        # 但标签里没有，仍算缺失——否则刷洗会把它当成已有封面直接跳过。
        embedded_count = row["track_cover_count"] or 0
        has_cover = track_count > 0 and embedded_count >= track_count
        folder_cover = bool(info.get("exists"))
        formats = {
            "flac": row["flac_count"] or 0,
            "mp3": row["mp3_count"] or 0,
            "m4a": row["m4a_count"] or 0,
        }
        dominant = max(formats, key=formats.get) if track_count else ""

        flags = []
        if track_count and not has_cover:
            flags.append("missing_cover")
        if folder_cover and 0 < info.get("side", 0) < 600:
            flags.append("low_res")
        if folder_cover and info.get("kb", 0) > 2048:
            flags.append("oversize")
        if track_count and (row["lyrics_count"] or 0) < track_count:
            flags.append("missing_lyrics")
        if (row["broken_count"] or 0) > 0 or (row["failed_count"] or 0) > 0:
            flags.append("abnormal")

        items.append(
            {
                "id": row["id"],
                "title": row["title"],
                "artist": row["artist_name"] or "未知艺术家",
                "artist_id": row["artist_id"],
                "dir": f"{row['artist_dir'] or ''}/{row['dir_name'] or ''}".strip("/"),
                "year": row["year"] or "",
                "track_count": track_count,
                "size": row["total_size"] or 0,
                "formats": formats,
                "dominant_format": dominant,
                "avg_bitrate": int(row["avg_bitrate"] or 0),
                "lyrics_count": row["lyrics_count"] or 0,
                "pending_count": row["pending_count"] or 0,
                "failed_count": row["failed_count"] or 0,
                "broken_count": row["broken_count"] or 0,
                "cover": {
                    "exists": has_cover,
                    "folder": folder_cover,
                    "embedded": embedded_count,
                    "side": info.get("side", 0),
                    "kb": info.get("kb", 0),
                    "square": info.get("square", False),
                    "url": (
                        f"/api/albums/{row['id']}/cover?v={info.get('mtime', 0)}"
                        if (has_cover or folder_cover)
                        else ""
                    ),
                },
                "flags": flags,
            }
        )
    return items


def list_albums(library_id: int | None, filter_key: str = "all",
                query: str = "", sort: str = "artist",
                page: int = 1, size: int = 24) -> dict:
    root = get_library_root()
    items = _decorate_albums(_album_rows(library_id), root)

    # 左侧筛选栏的计数：在过滤前基于全量专辑统计
    facets = {
        "all": len(items),
        "missing_cover": sum(1 for i in items if "missing_cover" in i["flags"]),
        "has_cover": sum(1 for i in items if i["cover"]["exists"]),
        "low_res": sum(1 for i in items if "low_res" in i["flags"]),
        "oversize": sum(1 for i in items if "oversize" in i["flags"]),
        "missing_lyrics": sum(1 for i in items if "missing_lyrics" in i["flags"]),
        "abnormal": sum(1 for i in items if "abnormal" in i["flags"]),
    }

    filter_key = (filter_key or "all").strip()
    query = (query or "").strip().lower()

    def _match(item):
        flags = item["flags"]
        if filter_key == "missing_cover":
            return "missing_cover" in flags
        if filter_key == "has_cover":
            return item["cover"]["exists"]
        if filter_key == "low_res":
            return "low_res" in flags
        if filter_key == "oversize":
            return "oversize" in flags
        if filter_key == "missing_lyrics":
            return "missing_lyrics" in flags
        if filter_key == "abnormal":
            return "abnormal" in flags
        return True

    items = [item for item in items if _match(item)]
    if query:
        items = [
            item
            for item in items
            if query in item["title"].lower() or query in item["artist"].lower()
        ]

    sorters = {
        "artist": lambda i: (i["artist"].lower(), i["title"].lower()),
        "title": lambda i: i["title"].lower(),
        "size": lambda i: -i["size"],
        "tracks": lambda i: -i["track_count"],
        "date": lambda i: -i["id"],
    }
    items.sort(key=sorters.get(sort, sorters["artist"]))

    total = len(items)
    page = max(1, int(page or 1))
    size = max(1, min(120, int(size or 24)))
    start = (page - 1) * size
    page_items = items[start : start + size]

    # 为封面 URL 补上访问令牌由前端拼接，这里不感知鉴权
    return {
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
        "items": page_items,
        "summary": _summarize(items),
        "facets": facets,
    }


def _summarize(items) -> dict:
    total = len(items)
    with_cover = sum(1 for i in items if i["cover"]["exists"])
    low_res = sum(1 for i in items if "low_res" in i["flags"])
    return {
        "albums": total,
        "with_cover": with_cover,
        "missing_cover": total - with_cover,
        "low_res": low_res,
        "tracks": sum(i["track_count"] for i in items),
    }


def track_reasons(row) -> list[str]:
    reasons = []
    if not (row["title"] or "").strip():
        reasons.append("缺少标题")
    if not (row["artist"] or "").strip():
        reasons.append("缺少艺术家")
    if not (row["album"] or "").strip():
        reasons.append("缺少专辑")
    if row["scrape_failed"]:
        reasons.append("刮削失败")
    if row["pending"] and not reasons:
        reasons.append("标签不完整")
    return reasons


def list_album_tracks(album_id: int) -> dict:
    rows = (
        get_db()
        .execute(
            "SELECT id, path, filename, ext, size, title, artist, album, album_artist,"
            " year, track_num, disc_num, duration, sample_rate, bitrate, has_cover,"
            " has_lyrics, pending, missing_tags, scrape_failed"
            " FROM tracks WHERE album_id=? ORDER BY disc_num, track_num, filename",
            (album_id,),
        )
        .fetchall()
    )
    tracks = []
    for row in rows:
        tracks.append(
            {
                "id": row["id"],
                "filename": row["filename"],
                "ext": row["ext"],
                "size": row["size"] or 0,
                "title": row["title"] or "",
                "artist": row["artist"] or "",
                "album": row["album"] or "",
                "album_artist": row["album_artist"] or "",
                "year": row["year"] or "",
                "track_num": row["track_num"],
                "disc_num": row["disc_num"],
                "duration": row["duration"] or 0,
                "sample_rate": row["sample_rate"] or 0,
                "bitrate": row["bitrate"] or 0,
                "has_cover": bool(row["has_cover"]),
                "has_lyrics": bool(row["has_lyrics"]),
                "reasons": track_reasons(row),
            }
        )
    return {"album_id": album_id, "tracks": tracks}


def list_abnormal_tracks(library_id: int | None, limit: int = 300,
                         check_files: bool = True) -> dict:
    sql = (
        "SELECT id, path, filename, ext, size, title, artist, album, has_cover,"
        " has_lyrics, pending, missing_tags, scrape_failed, album_id"
        " FROM tracks WHERE (title IS NULL OR TRIM(title)=''"
        " OR artist IS NULL OR TRIM(artist)=''"
        " OR album IS NULL OR TRIM(album)='' OR scrape_failed=1)"
    )
    params = []
    if library_id is not None:
        sql += " AND library_id=?"
        params.append(library_id)
    sql += " ORDER BY filename LIMIT ?"
    params.append(int(limit))
    rows = get_db().execute(sql, params).fetchall()

    items = []
    for row in rows:
        reasons = track_reasons(row)
        missing_file = False
        if check_files and not os.path.isfile(row["path"]):
            missing_file = True
            reasons.append("文件已丢失")
        items.append(
            {
                "id": row["id"],
                "filename": row["filename"],
                "ext": row["ext"],
                "size": row["size"] or 0,
                "title": row["title"] or "",
                "artist": row["artist"] or "",
                "album": row["album"] or "",
                "album_id": row["album_id"],
                "reasons": reasons,
                "missing_file": missing_file,
            }
        )
    return {"total": len(items), "items": items}


def overview(library_id: int | None) -> dict:
    db = get_db()
    where, params = "", []
    if library_id is not None:
        where = " WHERE library_id=?"
        params.append(library_id)

    row = db.execute(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(CASE WHEN has_cover=1 THEN 1 ELSE 0 END),0) AS cover,"
        " COALESCE(SUM(CASE WHEN has_lyrics=1 THEN 1 ELSE 0 END),0) AS lyrics,"
        " COALESCE(SUM(CASE WHEN pending=1 THEN 1 ELSE 0 END),0) AS pending,"
        " COALESCE(SUM(CASE WHEN scrape_failed=1 THEN 1 ELSE 0 END),0) AS failed,"
        " COALESCE(SUM(size),0) AS bytes,"
        " COALESCE(AVG(NULLIF(bitrate,0)),0) AS avg_bitrate,"
        " COALESCE(SUM(CASE WHEN sample_rate>=88200 THEN 1 ELSE 0 END),0) AS hires"
        " FROM tracks" + where,
        params,
    ).fetchone()

    abnormal_row = db.execute(
        "SELECT COUNT(*) AS total FROM tracks"
        + (" WHERE library_id=? AND" if library_id is not None else " WHERE")
        + " (title IS NULL OR TRIM(title)='' OR artist IS NULL OR TRIM(artist)=''"
        " OR album IS NULL OR TRIM(album)='' OR scrape_failed=1)",
        params,
    ).fetchone()

    formats = [
        dict(r)
        for r in db.execute(
            "SELECT ext, COUNT(*) AS count, COALESCE(SUM(size),0) AS bytes FROM tracks"
            + where
            + " GROUP BY ext ORDER BY count DESC",
            params,
        ).fetchall()
    ]
    total_tracks = row["total"] or 0
    for item in formats:
        item["percent"] = round(item["count"] * 100.0 / total_tracks, 1) if total_tracks else 0

    artist_row = db.execute(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(CASE WHEN cover_path IS NOT NULL AND cover_path != '' THEN 1 ELSE 0 END),0) AS cover"
        " FROM artists" + where,
        params,
    ).fetchone()

    albums = _decorate_albums(_album_rows(library_id), get_library_root())
    cover_sides = [a["cover"]["side"] for a in albums if a["cover"]["exists"] and a["cover"]["side"]]
    with_cover = sum(1 for a in albums if a["cover"]["exists"])
    low_res = sum(1 for a in albums if "low_res" in a["flags"])
    oversize = sum(1 for a in albums if "oversize" in a["flags"])
    missing_cover = sum(1 for a in albums if "missing_cover" in a["flags"])

    from repository.track_repository import get_scan_meta, get_scan_status

    return {
        "library_id": library_id,
        "tracks": {
            "total": total_tracks,
            "cover": row["cover"] or 0,
            "lyrics": row["lyrics"] or 0,
            "pending": row["pending"] or 0,
            "failed": row["failed"] or 0,
            "abnormal": abnormal_row["total"] or 0,
            "bytes": row["bytes"] or 0,
            "avg_bitrate": int(row["avg_bitrate"] or 0),
            "hires": row["hires"] or 0,
        },
        "albums": {
            "total": len(albums),
            "with_cover": with_cover,
            "missing_cover": missing_cover,
            "low_res": low_res,
            "oversize": oversize,
            "avg_cover_side": int(sum(cover_sides) / len(cover_sides)) if cover_sides else 0,
        },
        "artists": {
            "total": artist_row["total"] or 0,
            "cover": artist_row["cover"] or 0,
        },
        "formats": formats,
        "last_scan": get_scan_meta("last_scan") or "",
        "scan": get_scan_status(),
    }