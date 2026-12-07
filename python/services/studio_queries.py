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
from io import BytesIO
from pathlib import Path

from models.db import get_db
from repository.library_repository import get_library_root
from services.cover_policy import cover_mode
from services.cover_service import inspect_image

logger = logging.getLogger("tunetree")

ALBUM_COVER_FILENAME = "cover.jpg"

def _current_cover_mode() -> str:
    """当前封面模式；"封面模式"设置只影响统计口径，读不到时按内嵌处理。"""
    try:
        from repository.settings_repository import get_studio_settings

        return cover_mode(get_studio_settings())
    except Exception:  # noqa: BLE001
        logger.debug("读取封面模式失败，回退内嵌", exc_info=True)
        return "embed"


# 内嵌封面解析缓存：(路径, mtime, 体积) -> {side, kb}
_embedded_cache: dict[tuple, dict] = {}
_embedded_lock = threading.Lock()


def embedded_cover_info(path: str | None) -> dict:
    """读取音频文件内嵌封面的边长与体积（只解析标签，不解码整首歌）。

    只有 has_cover=1 的曲目才会调用，所以一次列表请求最多解析百来首；
    结果按 (路径, mtime, 体积) 缓存，重复刷新几乎零成本。
    """
    empty = {"exists": False, "side": 0, "kb": 0}
    if not path:
        return empty
    try:
        stat = os.stat(path)
    except OSError:
        return empty
    key = (str(path), int(stat.st_mtime), stat.st_size)
    with _embedded_lock:
        cached = _embedded_cache.get(key)
    if cached is not None:
        return cached

    info = dict(empty)
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path)
        data = None
        pictures = getattr(audio, "pictures", None)
        if pictures:
            data = pictures[0].data
        else:
            tags = getattr(audio, "tags", None) or {}
            apic = tags.getall("APIC") if hasattr(tags, "getall") else []
            if apic:
                data = apic[0].data
            elif getattr(audio, "tags", None) and audio.tags.get("covr"):
                data = bytes(audio.tags.get("covr")[0])
        if data:
            parsed = inspect_image(data[:512 * 1024])
            if parsed.get("width"):
                info = {
                    "exists": True,
                    "side": int(parsed["width"]),
                    "kb": round(len(data) / 1024, 1),
                }
    except Exception:  # noqa: BLE001 —— 单个损坏文件不能拖垮整个列表
        logger.debug("读取内嵌封面失败: %s", path, exc_info=True)

    with _embedded_lock:
        if len(_embedded_cache) > 20000:
            _embedded_cache.clear()
        _embedded_cache[key] = info
    return info

# 「标签完整」的统一判据：曲库预览、元数据概况、刷洗预览都必须用这一套，
# 否则同一批曲目在不同页面会得到三个不同的「完整」数字。
# 只判标题/艺术家/专辑会漏掉年份、音轨号这些整理时真正依赖的字段。
TAG_FIELDS = (
    ("title", "标题"),
    ("artist", "艺术家"),
    ("album", "专辑"),
    ("year", "年份"),
    ("track_num", "音轨号"),
)
TAG_STATE_FIELDS = (("pending", "待定"), ("scrape_failed", "刮削失败"))


def _field(row, key):
    try:
        return row[key]
    except (IndexError, KeyError):
        return None


def tag_gaps(row) -> list[str]:
    """返回该曲目标签缺失的字段名（中文，用于界面提示）。空列表表示完整。"""
    gaps = []
    for key, label in TAG_FIELDS:
        value = _field(row, key)
        if key == "track_num":
            if not value:
                gaps.append(label)
        elif not str(value or "").strip():
            gaps.append(label)
    for key, label in TAG_STATE_FIELDS:
        if _field(row, key):
            gaps.append(label)
    return gaps


def tag_complete(row) -> bool:
    return not tag_gaps(row)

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


def _album_rows(library_id: int | None, album_id: int | None = None) -> list:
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
                 ORDER BY t2.id LIMIT 1) AS sample_track_path,
               (SELECT t3.path FROM tracks t3 WHERE t3.album_id = al.id
                 AND t3.has_cover = 1 ORDER BY t3.id LIMIT 1) AS sample_cover_path,
               (SELECT t3.id FROM tracks t3 WHERE t3.album_id = al.id
                 AND t3.has_cover = 1 ORDER BY t3.id LIMIT 1) AS sample_cover_track_id,
               (SELECT t3.title FROM tracks t3 WHERE t3.album_id = al.id
                 AND t3.has_cover = 1 ORDER BY t3.id LIMIT 1) AS sample_cover_title
        FROM albums al
        LEFT JOIN artists ar ON ar.id = al.artist_id
        LEFT JOIN tracks t ON t.album_id = al.id
    """
    params = []
    if album_id is not None:
        sql += " WHERE al.id=?"
        params.append(album_id)
    elif library_id is not None:
        sql += " WHERE al.library_id=?"
        params.append(library_id)
    sql += " GROUP BY al.id"
    return get_db().execute(sql, params).fetchall()


def _album_row(album_id: int):
    """按 id 取单张专辑的聚合行，字段与 _album_rows 完全一致。"""
    rows = _album_rows(None, album_id=album_id)
    return rows[0] if rows else None


def _decorate_albums(rows, root: Path | None, mode: str | None = None) -> list[dict]:
    mode = mode or _current_cover_mode()
    paths = [_album_cover_path(row, root) for row in rows]
    with ThreadPoolExecutor(max_workers=8) as executor:
        infos = list(executor.map(cover_info, paths))
        embedded = list(
            executor.map(
                lambda row: (
                    embedded_cover_info(row["sample_cover_path"])
                    if row["track_cover_count"]
                    else {"exists": False, "side": 0, "kb": 0}
                ),
                rows,
            )
        )

    items = []
    for row, path, info, emb in zip(rows, paths, infos, embedded):
        track_count = row["track_count"] or 0
        embedded_count = row["track_cover_count"] or 0
        all_embedded = track_count > 0 and embedded_count >= track_count
        folder_cover = bool(info.get("exists"))
        # 口径随封面模式走：
        #   embed  —— 以标签内是否有内嵌封面为准，目录里放着 cover.jpg 也算缺失
        #   folder —— 只看专辑目录里的 cover.jpg，不管内嵌
        if mode == "folder":
            has_cover = folder_cover
            shown = info if folder_cover else {"side": 0, "kb": 0}
        else:
            has_cover = all_embedded
            shown = emb if all_embedded else {"side": 0, "kb": 0}
        formats = {
            "flac": row["flac_count"] or 0,
            "mp3": row["mp3_count"] or 0,
            "m4a": row["m4a_count"] or 0,
        }
        dominant = max(formats, key=formats.get) if track_count else ""

        flags = []
        if track_count and not has_cover:
            flags.append("missing_cover")
        shown_side = shown.get("side", 0) or 0
        shown_kb = shown.get("kb", 0) or 0
        if has_cover and 0 < shown_side < 600:
            flags.append("low_res")
        if has_cover and shown_kb > 2048:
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
                    "mode": mode,
                    "folder": folder_cover,
                    "folder_side": info.get("side", 0),
                    "folder_kb": info.get("kb", 0),
                    "embedded": embedded_count,
                    "embedded_side": emb.get("side", 0),
                    "embedded_kb": emb.get("kb", 0),
                    # 内嵌口径下专辑封面取自「第一首有内嵌封面的曲目」，
                    # 把这首点出来，用户才知道 N×N 到底是谁的图。
                    "embedded_track_id": row["sample_cover_track_id"],
                    "embedded_track_title": row["sample_cover_title"] or "",
                    "side": shown_side,
                    "kb": shown_kb,
                    "square": (info if mode == "folder" else emb).get("square", False),
                    "url": (
                        f"/api/albums/{row['id']}/cover?v={info.get('mtime') or int(row['updated_at'] or 0)}"
                        if has_cover
                        else ""
                    ),
                },
                "flags": flags,
            }
        )
    return items


def _all_track_rows(library_id: int | None) -> list:
    sql = (
        "SELECT id, album_id, path, filename, title, artist, album, album_artist, year,"
        " track_num, ext, size, bitrate, sample_rate, has_cover, has_lyrics,"
        " pending, scrape_failed FROM tracks"
    )
    params = []
    if library_id is not None:
        sql += " WHERE library_id=?"
        params.append(library_id)
    sql += " ORDER BY id"
    return get_db().execute(sql, params).fetchall()


def list_albums(library_id: int | None, filter_key: str = "all",
                query: str = "", sort: str = "artist",
                page: int = 1, size: int = 24, mode: str | None = None) -> dict:
    root = get_library_root()
    mode = mode or _current_cover_mode()
    items = _decorate_albums(_album_rows(library_id), root, mode)
    tracks = _all_track_rows(library_id)

    # 专辑级「标签不完整」：只要专辑内有一首曲目标签有缺字段就计入，
    # 与单曲模式、刷洗预览共用 tag_gaps()，保证两个页面能对上数。
    gap_count_by_album: dict[int, int] = {}
    for track in tracks:
        if track["album_id"] and tag_gaps(track):
            gap_count_by_album[track["album_id"]] = gap_count_by_album.get(track["album_id"], 0) + 1
    for item in items:
        item["tag_gap_count"] = gap_count_by_album.get(item["id"], 0)
        if item["tag_gap_count"]:
            item["flags"].append("incomplete_tags")

    # 左侧筛选栏的计数：在过滤前基于全量专辑统计
    facets = {
        "all": len(items),
        "missing_cover": sum(1 for i in items if "missing_cover" in i["flags"]),
        "has_cover": sum(1 for i in items if i["cover"]["exists"]),
        "low_res": sum(1 for i in items if "low_res" in i["flags"]),
        "oversize": sum(1 for i in items if "oversize" in i["flags"]),
        "missing_lyrics": sum(1 for i in items if "missing_lyrics" in i["flags"]),
        "incomplete_tags": sum(1 for i in items if "incomplete_tags" in i["flags"]),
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
        if filter_key == "incomplete_tags":
            return "incomplete_tags" in flags
        if filter_key == "abnormal":
            return "abnormal" in flags
        return True

    items = [item for item in items if _match(item)]
    if query:
        # 专辑模式下也要能按曲名/文件名搜到专辑，并提示命中的曲目数
        hits: dict[int, int] = {}
        for track in tracks:
            text = " ".join(
                str(track[k] or "") for k in ("title", "artist", "album", "filename")
            ).lower()
            if query in text and track["album_id"]:
                hits[track["album_id"]] = hits.get(track["album_id"], 0) + 1
        for item in items:
            item["query_track_hits"] = hits.get(item["id"], 0)
        items = [
            item
            for item in items
            if query in item["title"].lower()
            or query in item["artist"].lower()
            or item.get("query_track_hits", 0) > 0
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
        "cover_mode": mode,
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
        emb = (
            embedded_cover_info(row["path"])
            if row["has_cover"]
            else {"side": 0, "kb": 0}
        )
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
                "embedded_side": emb.get("side", 0),
                "embedded_kb": emb.get("kb", 0),
                "has_lyrics": bool(row["has_lyrics"]),
                "reasons": track_reasons(row),
            }
        )
    album_payload = None
    row = _album_row(album_id)
    if row is not None:
        album_payload = _decorate_albums([row], get_library_root())[0]
        album_payload["tag_gap_count"] = sum(1 for r in rows if tag_gaps(r))
    return {"album_id": album_id, "album": album_payload, "tracks": tracks}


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

    mode = _current_cover_mode()
    albums = _decorate_albums(_album_rows(library_id), get_library_root(), mode)
    cover_sides = [a["cover"]["side"] for a in albums if a["cover"]["exists"] and a["cover"]["side"]]
    with_cover = sum(1 for a in albums if a["cover"]["exists"])
    low_res = sum(1 for a in albums if "low_res" in a["flags"])
    oversize = sum(1 for a in albums if "oversize" in a["flags"])
    missing_cover = sum(1 for a in albums if "missing_cover" in a["flags"])

    # 首页覆盖率统一按「单曲」口径：分母是曲目数，不是专辑数。
    # 目录封面模式下，一首歌算「有封面」当且仅当它所属专辑目录里有 cover.jpg。
    if mode == "folder":
        covered_tracks = sum(a["track_count"] for a in albums if a["cover"]["exists"])
    else:
        covered_tracks = row["cover"] or 0
    coverage = round(covered_tracks * 100.0 / total_tracks, 1) if total_tracks else 0

    # 标签完整度用的判据与曲库预览、刷洗预览完全一致（tag_gaps）
    track_rows = _all_track_rows(library_id)
    incomplete_tracks = sum(1 for t in track_rows if tag_gaps(t))
    incomplete_albums = len(
        {t["album_id"] for t in track_rows if t["album_id"] and tag_gaps(t)}
    )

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
            "tags_complete": total_tracks - incomplete_tracks,
            "tags_incomplete": incomplete_tracks,
            "cover_covered": covered_tracks,
            "cover_coverage": coverage,
        },
        "albums": {
            "total": len(albums),
            "with_cover": with_cover,
            "missing_cover": missing_cover,
            "low_res": low_res,
            "oversize": oversize,
            "incomplete_tags": incomplete_albums,
            "avg_cover_side": int(sum(cover_sides) / len(cover_sides)) if cover_sides else 0,
        },
        "artists": {
            "total": artist_row["total"] or 0,
            "cover": artist_row["cover"] or 0,
        },
        "cover_mode": mode,
        "formats": formats,
        "last_scan": get_scan_meta("last_scan") or "",
        "scan": get_scan_status(),
    }


TRACK_FILTERS = (
    "all",
    "missing_cover",
    "has_cover",
    "missing_lyrics",
    "incomplete_tags",
    "abnormal",
    "orphan",
)


def list_tracks(library_id: int | None, filter_key: str = "all",
                query: str = "", sort: str = "artist",
                page: int = 1, size: int = 50, mode: str | None = None) -> dict:
    """单曲口径的曲库列表。

    专辑口径会把「没有归属专辑」的曲目（扫描时 pending / 匹配不到专辑）整批藏起来，
    所以这里以 tracks 表为起点，任何曲目都能出现在列表里，并带 album_id 供前端跳转。

    封面口径随模式走：内嵌模式看 has_cover（标签内），目录模式看所属专辑目录
    是否有 cover.jpg——两种模式的「缺失封面」数量本来就不同。
    """
    rows = _all_track_rows(library_id)
    mode = mode or _current_cover_mode()
    folder_cover: dict[int, bool] = {}
    if mode == "folder":
        root = get_library_root()
        for album_row in _album_rows(library_id):
            folder_cover[album_row["id"]] = bool(
                cover_info(_album_cover_path(album_row, root)).get("exists")
            )

    items = []
    for row in rows:
        gaps = tag_gaps(row)
        album_id = row["album_id"]
        embedded = bool(row["has_cover"])
        if mode == "folder":
            has_cover = bool(folder_cover.get(album_id)) if album_id else False
        else:
            has_cover = embedded
        emb_info = embedded_cover_info(row["path"]) if embedded else {"side": 0, "kb": 0}
        items.append(
            {
                "id": row["id"],
                "album_id": album_id,
                "title": row["title"] or "",
                "filename": row["filename"] or "",
                "artist": row["artist"] or "未知艺术家",
                "album": row["album"] or "未归属专辑",
                "year": row["year"] or "",
                "track_num": row["track_num"],
                "ext": row["ext"] or "",
                "size": row["size"] or 0,
                "bitrate": row["bitrate"] or 0,
                "sample_rate": row["sample_rate"] or 0,
                "has_cover": has_cover,
                "embedded_cover": embedded,
                "embedded_side": emb_info.get("side", 0),
                "embedded_kb": emb_info.get("kb", 0),
                "cover_mode": mode,
                "has_lyrics": bool(row["has_lyrics"]),
                "pending": bool(row["pending"]),
                "failed": bool(row["scrape_failed"]),
                "gaps": gaps,
                "orphan": album_id is None,
                "abnormal": (
                    not (row["title"] or "").strip()
                    or not (row["artist"] or "").strip()
                    or not (row["album"] or "").strip()
                    or bool(row["scrape_failed"])
                ),
            }
        )

    facets = {
        "all": len(items),
        "missing_cover": sum(1 for i in items if not i["has_cover"]),
        "has_cover": sum(1 for i in items if i["has_cover"]),
        "missing_lyrics": sum(1 for i in items if not i["has_lyrics"]),
        "incomplete_tags": sum(1 for i in items if i["gaps"]),
        "abnormal": sum(1 for i in items if i["abnormal"]),
        "orphan": sum(1 for i in items if i["orphan"]),
    }

    filter_key = (filter_key or "all").strip()
    if filter_key not in TRACK_FILTERS:
        filter_key = "all"

    query = (query or "").strip().lower()
    if query:
        items = [
            item
            for item in items
            if query in item["title"].lower()
            or query in item["artist"].lower()
            or query in item["album"].lower()
            or query in item["filename"].lower()
        ]

    if filter_key == "missing_cover":
        items = [i for i in items if not i["has_cover"]]
    elif filter_key == "has_cover":
        items = [i for i in items if i["has_cover"]]
    elif filter_key == "missing_lyrics":
        items = [i for i in items if not i["has_lyrics"]]
    elif filter_key == "incomplete_tags":
        items = [i for i in items if i["gaps"]]
    elif filter_key == "abnormal":
        items = [i for i in items if i["abnormal"]]
    elif filter_key == "orphan":
        items = [i for i in items if i["orphan"]]

    sorters = {
        "artist": lambda i: (i["artist"].lower(), i["album"].lower(),
                             i["track_num"] or 0, i["title"].lower()),
        "title": lambda i: i["title"].lower(),
        "album": lambda i: (i["album"].lower(), i["track_num"] or 0),
        "size": lambda i: -i["size"],
        "date": lambda i: -i["id"],
    }
    items.sort(key=sorters.get(sort, sorters["artist"]))

    total = len(items)
    page = max(1, int(page or 1))
    size = max(1, min(200, int(size or 50)))
    start = (page - 1) * size
    pages = max(1, (total + size - 1) // size)

    return {
        "total": total,
        "page": page,
        "size": size,
        "pages": pages,
        "facets": facets,
        "items": items[start : start + size],
        "mode": "tracks",
        "cover_mode": mode,
    }
