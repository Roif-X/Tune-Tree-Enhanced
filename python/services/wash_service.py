"""
刷洗元数据服务

「刷洗」= 在不改变音频本体的前提下，重写封面、标签与歌词：
1. 封面：按规范重新抓取更高分辨率封面、压缩超大封面、补齐缺失封面；
2. 标签：清理空白/全角字符、去除音质广告后缀、补齐缺失字段、规范音轨号；
3. 歌词：补全缺失歌词（可选覆盖）。
4. 破坏性清理：删除封面（按封面模式删内嵌/目录 cover.jpg）、删除歌词、
   清除全部内嵌元数据。三者优先于同类「补全」动作，勾选后对应补全自动失效。

任务通过 services.job_service 在后台线程执行，前端轮询进度；
所有写操作都尽量「能少写就少写」——值为空或未变化时不触碰文件，
避免无意义地刷新 mtime 导致下次扫描全量更新。
"""

import logging
import os
import re
import time
import unicodedata
from pathlib import Path

from models.db import get_db
from repository.album_repository import ensure_album
from repository.artist_repository import ensure_artist
from repository.library_repository import get_current_library_id, get_library_root
from services.cover_policy import cover_blocked, cover_mode, write_targets
from services.studio_queries import tag_complete
from repository.track_repository import (
    add_op_log,
    commit,
    get_tracks_by_album_id,
    get_tracks_by_ids,
    recalc_pending,
    update_track_metadata,
)
from services.cover_service import (
    fetch_high_res_cover,
    inspect_image,
    is_square,
    optimize_cover,
)
from services.metadata_scraper import MetadataScraper
from utils.metadata import (
    get_cover_b64,
    normalize_str,
    read_metadata,
    remove_cover,
    strip_metadata,
    write_cover,
    write_lyrics,
    write_metadata,
)

logger = logging.getLogger("tunetree")

ALBUM_COVER_FILENAME = "cover.jpg"
# 预览完整清单的上限：避免超大库一次把几万条塞进响应
MAX_PLAN_ITEMS = 3000
# 逐首封面没有专辑信息可交叉验证，必须靠歌名/艺术家匹配度兜底：
# 正序、反序两次都低于该百分比就跳过，宁可不写也不塞错图。
TRACK_COVER_MIN_MATCH = 60
scraper = MetadataScraper()

# 日志/提示里展示的音源名称
SOURCE_NAMES = {
    "apple": "Apple Music",
    "qq": "QQ音乐",
    "cloud": "网易云音乐",
    "kugou": "酷狗音乐",
}

# 音质/来源类广告后缀：只清理「明显与曲名无关」的标记，避免误伤版本信息
JUNK_SUFFIX_PATTERNS = [
    r"[\(\[【]\s*(?:hi[\s-]?res|hires|320\s*k(?:bps)?|128\s*k(?:bps)?|flac|ape|wav|dsd|无损|高音质|高清|试听版?|官方版?|铃声版?)\s*[\)\]】]",
    r"\s*[-_]\s*(?:copy|副本)\s*$",
]
_LEADING_TRACK_RE = re.compile(r"^\s*0*(\d{1,3})\s*[.\-、_]\s*")


# --------------------------------------------------------------------------
# 文本规范化
# --------------------------------------------------------------------------
def clean_text(value) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = "".join(ch for ch in text if ord(ch) >= 32)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def clean_title(value: str, track_num=None, settings: dict | None = None) -> str:
    settings = settings or {}
    if settings.get("normalize_whitespace", True):
        text = clean_text(value)
    else:
        # 未开启空白/全角规范化时保留原文，只做去广告后缀
        text = str(value or "").strip()
    if not text:
        return text
    if settings.get("strip_junk_suffix", True):
        for pattern in JUNK_SUFFIX_PATTERNS:
            text = re.sub(pattern, "", text, flags=re.IGNORECASE).strip()
        match = _LEADING_TRACK_RE.match(text)
        if match:
            number = int(match.group(1))
            # 只有与音轨号一致（或音轨号缺失）时才去掉前缀，避免误删 "1973" 这类歌名
            if track_num in (None, "", number) or number == int(track_num or 0):
                stripped = text[match.end():].strip()
                if stripped:
                    text = stripped
    return text


def clean_artist(value: str, separator: str = "、", normalize: bool = True) -> str:
    text = clean_text(value) if normalize else str(value or "").strip()
    if not text:
        return text
    # 分号几乎不会出现在艺人名里，统一替换为设置的连接符
    text = re.sub(r"\s*[;；]\s*", separator, text)
    text = re.sub(r"[、]{2,}", "、", text)
    return text.strip(" 、,，/&")


def clean_album(value: str) -> str:
    return clean_text(value)


def normalize_year(value) -> str:
    text = clean_text(value)
    match = re.search(r"(19|20)\d{2}", text)
    return match.group(0) if match else text


# --------------------------------------------------------------------------
# 范围解析
# --------------------------------------------------------------------------
def _library_id_or_current(library_id):
    return library_id if library_id is not None else get_current_library_id()


def _album_rows(library_id: int | None) -> list:
    sql = (
        "SELECT al.id, al.title, al.cover_path, al.dir_name, al.year,"
        " ar.id AS artist_id, ar.name AS artist_name, ar.dir_name AS artist_dir,"
        " COUNT(t.id) AS track_count,"
        " COALESCE(SUM(CASE WHEN t.has_cover=1 THEN 1 ELSE 0 END),0) AS track_cover_count"
        " FROM albums al"
        " LEFT JOIN artists ar ON ar.id=al.artist_id"
        " LEFT JOIN tracks t ON t.album_id=al.id"
    )
    params = []
    if library_id is not None:
        sql += " WHERE al.library_id=?"
        params.append(library_id)
    sql += " GROUP BY al.id"
    return get_db().execute(sql, params).fetchall()


def _track_rows(library_id: int | None) -> list:
    sql = (
        "SELECT id, path, filename, ext, title, artist, album, album_artist, year,"
        " track_num, has_cover, has_lyrics, album_id, artist_id, scrape_failed, pending"
        " FROM tracks"
    )
    params = []
    if library_id is not None:
        sql += " WHERE library_id=?"
        params.append(library_id)
    return get_db().execute(sql, params).fetchall()


def resolve_scope(scope: dict, library_id: int | None) -> tuple[list, list]:
    """把前端选择的范围解析为 (专辑行列表, 曲目行列表)。"""
    scope = scope or {}
    mode = scope.get("mode") or "all"
    library_id = _library_id_or_current(library_id)

    if mode == "tracks":
        ids = [int(i) for i in scope.get("track_ids") or []]
        tracks = get_tracks_by_ids(ids, library_id=library_id) if ids else []
        album_ids = sorted({t["album_id"] for t in tracks if t["album_id"]})
        albums = _albums_by_ids(album_ids)
        return albums, list(tracks)

    if mode == "albums":
        ids = [int(i) for i in scope.get("album_ids") or []]
        albums = _albums_by_ids(ids)
        tracks = []
        for album_id in ids:
            tracks.extend(get_tracks_by_album_id(album_id))
        return albums, tracks

    if mode == "filter":
        from services.studio_queries import list_albums, list_tracks

        filter_key = scope.get("filter") or "all"
        # 曲库预览在「单曲」视图里筛选时，范围也必须按单曲算：
        # 例如「缺失封面」在目录口径下按专辑 cover.jpg 判，不许退回专辑口径。
        if scope.get("track_mode"):
            ids = []
            page = 1
            while True:
                result = list_tracks(library_id, filter_key=filter_key, size=200, page=page)
                ids.extend(item["id"] for item in result["items"])
                if page >= result.get("pages", 1):
                    break
                page += 1
            tracks = get_tracks_by_ids(ids, library_id=library_id) if ids else []
            album_ids = sorted({t["album_id"] for t in tracks if t["album_id"]})
            return _albums_by_ids(album_ids), list(tracks)

        # 专辑口径：list_albums 的 size 是分页保护（上限 120），直接传 100000 只会拿到
        # 第一页，导致「700 首缺封面」只算成 104 首。这里按页取全量。
        ids = []
        page = 1
        while True:
            result = list_albums(library_id, filter_key=filter_key, size=120, page=page)
            ids.extend(item["id"] for item in result["items"])
            if page >= result.get("pages", 1):
                break
            page += 1
        albums = _albums_by_ids(ids)
        tracks = []
        for album_id in ids:
            tracks.extend(get_tracks_by_album_id(album_id))
        return albums, tracks

    if mode == "abnormal":
        from services.studio_queries import list_abnormal_tracks

        result = list_abnormal_tracks(library_id, limit=100000, check_files=False)
        ids = [item["id"] for item in result["items"]]
        tracks = get_tracks_by_ids(ids, library_id=library_id) if ids else []
        album_ids = sorted({t["album_id"] for t in tracks if t["album_id"]})
        return _albums_by_ids(album_ids), list(tracks)

    # all
    return _album_rows(library_id), _track_rows(library_id)


def _albums_by_ids(ids: list[int]) -> list:
    ids = [int(i) for i in ids if i]
    if not ids:
        return []
    placeholders = ",".join("?" * len(ids))
    sql = (
        "SELECT al.id, al.title, al.cover_path, al.dir_name, al.year,"
        " ar.id AS artist_id, ar.name AS artist_name, ar.dir_name AS artist_dir,"
        " (SELECT COUNT(*) FROM tracks t WHERE t.album_id=al.id) AS track_count,"
        " (SELECT COUNT(*) FROM tracks t WHERE t.album_id=al.id AND t.has_cover=1)"
        "   AS track_cover_count"
        " FROM albums al LEFT JOIN artists ar ON ar.id=al.artist_id"
        f" WHERE al.id IN ({placeholders})"
    )
    return get_db().execute(sql, ids).fetchall()


# --------------------------------------------------------------------------
# 封面处理
# --------------------------------------------------------------------------
def album_track_dir(album) -> Path | None:
    """专辑曲目实际所在目录（取第一首还在盘上的歌）。

    未按 {艺术家}/{专辑}/ 整理的库，artist_dir/album_dir 只是标签生成的计划名，
    磁盘上并不存在；封面要跟着歌走。所有曲目都已不在盘上时返回 None，
    绝不把不存在的计划目录当成落盘位置——否则会凭空建出空目录。
    """
    try:
        tracks = get_tracks_by_album_id(album["id"])
    except Exception:  # noqa: BLE001
        return None
    fallback = None
    for track in tracks:
        path = track["path"]
        if not path:
            continue
        try:
            if os.path.isfile(path):
                return Path(path).parent
            parent = Path(path).parent
            if fallback is None and os.path.isdir(parent):
                fallback = parent
        except (OSError, ValueError):
            continue
    return fallback


def album_cover_path(album, root: Path | None) -> Path | None:
    cover_path = album["cover_path"] if "cover_path" in album.keys() else None
    if cover_path and os.path.isfile(cover_path):
        return Path(cover_path)
    track_dir = album_track_dir(album)
    if track_dir is not None:
        candidate = track_dir / ALBUM_COVER_FILENAME
        return candidate
    if root is None or not album["artist_dir"] or not album["dir_name"]:
        return None
    candidate = Path(root) / album["artist_dir"] / album["dir_name"] / ALBUM_COVER_FILENAME
    return candidate


def current_album_cover(album, root: Path | None, mode: str | None = None) -> dict:
    """读取专辑当前封面，按封面模式区分「算不算已有」。

    内嵌封面跟着文件走，目录 cover.jpg 属于专辑目录；两种口径不能混着判。
    目录模式要补的是 cover.jpg，内嵌模式要补的是标签里的图：
    - folder：以 cover.jpg 是否存在为准，源图优先取目录，缺目录时回退内嵌；
    - embed / both：以内嵌是否存在为准（both 还要求目录也有）；
    - 不传 mode 时保持旧行为（内嵌优先），供只读预览/测试使用。
    """
    embedded = {"exists": False, "data": None, "info": {}, "from": "embedded"}
    tracks = get_tracks_by_album_id(album["id"])
    for track in tracks:
        if not track["has_cover"]:
            continue
        data_url = get_cover_b64(track["path"])
        if not data_url or "," not in data_url:
            continue
        import base64

        try:
            data = base64.b64decode(data_url.split(",", 1)[1])
        except Exception:  # noqa: BLE001
            continue
        info = inspect_image(data)
        if info.get("width"):
            embedded = {
                "exists": True,
                "data": data,
                "info": info,
                "from": "embedded",
                "track_title": track["title"] or track["filename"],
            }
            break

    folder = {"exists": False, "data": None, "info": {}, "path": None, "from": "file"}
    path = album_cover_path(album, root)
    if path is not None:
        try:
            is_file = path.is_file()
        except (OSError, ValueError):
            is_file = False
        if is_file:
            try:
                data = path.read_bytes()
                info = inspect_image(data)
                if info.get("width"):
                    folder = {"exists": True, "data": data, "info": info, "path": path, "from": "file"}
            except OSError:
                pass

    target = mode if mode in ("embed", "folder", "both") else "embed"
    if target == "folder":
        exists = folder["exists"]
    elif target == "both":
        exists = embedded["exists"] and folder["exists"]
    else:
        exists = embedded["exists"]

    if target == "folder" and folder["exists"]:
        primary = folder
    elif embedded["exists"]:
        primary = embedded
    else:
        primary = folder

    return {
        "data": primary["data"],
        "info": primary["info"] or {},
        "path": folder["path"],
        "from": primary["from"] if primary["exists"] else "none",
        "exists": exists,
        "mode": target,
        "embedded": embedded,
        "folder": folder,
        # both 模式下两处各自清晰度不同：判断是否要升级看较弱的一侧，
        # 写盘时不能低于较强的一侧，否则会拿低清图覆盖已有的高清封面。
        "min_side": (
            min(
                [s for s in (int(embedded["info"].get("width") or 0),
                             int(folder["info"].get("width") or 0)) if s] or [0]
            )
            if target == "both"
            else int(primary["info"].get("width") or 0)
        ),
        "max_side": (
            max(
                int(embedded["info"].get("width") or 0),
                int(folder["info"].get("width") or 0),
            )
            if target == "both"
            else int(primary["info"].get("width") or 0)
        ),
    }


def _needs_cover_action(album, cover_state: dict, actions: dict,
                        settings: dict) -> str | None:
    """判断专辑需要哪种封面操作，返回 'missing'/'upgrade'/'compress'/'force'。"""
    conf = settings.get("cover", {})
    min_side = int(conf.get("min_side", 1000))
    max_kb = int(conf.get("max_kb", 2048))
    compress_side = int(conf.get("compress_max_side", 1500))

    info = cover_state.get("info") or {}
    exists = bool(cover_state.get("exists", bool(info.get("width"))))
    # both 模式要求两处都有封面，清晰度按较弱的一侧算，否则低清的那处永远补不上
    side = int(
        cover_state.get("min_side")
        or info.get("width")
        or 0
    )
    kb = round(len(cover_state.get("data") or b"") / 1024, 1)

    if actions.get("cover_force"):
        return "force"
    if not exists and (actions.get("cover_missing") or actions.get("cover_upgrade")):
        return "missing"
    # 目标分辨率 0 = 最高：只要有封面就尝试按音源最高画质重取（不值得替换时后面会跳过）
    if exists and actions.get("cover_upgrade") and (min_side <= 0 or side < min_side):
        return "upgrade"
    # 「覆盖已有更清晰的封面」：不论现有封面多清晰，都重新抓取覆盖
    if exists and actions.get("cover_upgrade") and conf.get("overwrite_clearer"):
        return "upgrade"
    if exists and actions.get("cover_compress") and compress_side > 0 and (
        (max_kb > 0 and kb > max_kb) or side > compress_side
    ):
        return "compress"
    return None


def _write_album_cover_file(album, data: bytes, root: Path | None) -> Path | None:
    if root is None:
        return None
    # 跟着歌曲走：只写到专辑曲目真实所在的、已存在的目录。
    # 定位不到就跳过，绝不按 artist_dir/album_dir 新建目录——那会在音乐库里
    # 凭空多出一串空目录，只为了放一张 cover.jpg。
    target_dir = album_track_dir(album)
    if target_dir is None:
        logger.warning("找不到专辑「%s」曲目所在目录，跳过封面落盘", album["title"])
        return None
    try:
        if not target_dir.is_dir():
            logger.warning("专辑目录不存在，跳过封面落盘：%s", target_dir)
            return None
        target = target_dir / ALBUM_COVER_FILENAME
        target.write_bytes(data)
        get_db().execute(
            "UPDATE albums SET cover_path=?, updated_at=? WHERE id=?",
            (str(target), __import__("time").time(), album["id"]),
        )
        return target
    except OSError as exc:
        logger.warning("写入专辑封面失败 %s: %s", album["title"], exc)
        return None


def _embed_cover(album_id: int, data: bytes, mime: str = "image/jpeg",
                 only_missing: bool = True) -> int:
    """把封面写入音频内嵌标签，返回写入数量。"""
    written = 0
    for track in get_tracks_by_album_id(album_id):
        if only_missing and track["has_cover"]:
            continue
        try:
            write_cover(track["path"], data, mime)
            update_track_metadata(track["id"], {"has_cover": 1})
            written += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("写入内嵌封面失败 %s: %s", track["filename"], exc)
    return written


def _scrape_for_album(album, settings: dict | None = None) -> tuple[dict | None, object]:
    """用专辑内第一首有效曲目发起刮削。"""
    tracks = get_tracks_by_album_id(album["id"])
    if not tracks:
        return None, None
    tracks = sorted(
        tracks,
        key=lambda t: (t["disc_num"] or 0, t["track_num"] or 0, t["filename"]),
    )
    candidate = tracks[0]
    for track in tracks:
        if (track["title"] or "").strip() and (track["artist"] or "").strip():
            candidate = track
            break
    meta = {
        "title": candidate["title"],
        "artist": candidate["artist"],
        "album": candidate["album"],
    }
    return (
        scraper.scrape_with_priority(
            candidate["path"], meta, (settings or {}).get("sources")
        ),
        candidate,
    )


def process_album_cover(album, action: str, actions: dict,
                        settings: dict) -> dict:
    """执行单张专辑的封面操作，返回 {changed, saved_bytes, message}。"""
    root = get_library_root()
    conf = settings.get("cover", {})
    mode = cover_mode(settings)
    state = current_album_cover(album, root, mode)
    info = state.get("info") or {}
    old_bytes = len(state.get("data") or b"") if state.get("exists") else 0
    # 目标位置本来就没有封面时，取到的图不会被拿来和「已有」比较清晰度；
    # both 模式下按两处中较清晰的一侧做下限，避免新图把已有的高清封面盖成低清。
    old_side = int(state.get("max_side") or info.get("width") or 0) if state.get("exists") else 0

    new_data = None
    note = ""

    if action in ("missing", "upgrade", "force"):
        scraped, _ = _scrape_for_album(album, settings)
        if scraped:
            source = scraped.get("_source") or ""
            source_id = scraped.get("_id") or ""
            fetched = fetch_high_res_cover(
                source, source_id, int(conf.get("min_side", 1000))
            )
            if fetched:
                new_data = fetched["data"]
                note = (
                    f"{fetched['width']}×{fetched['height']}"
                    f"（{SOURCE_NAMES.get(source, source)}）"
                )
            elif scraped.get("_cover_data"):
                import base64

                new_data = base64.b64decode(scraped["_cover_data"])
                note = "500×500（刮削接口）"

    if new_data is None and action == "missing":
        # 目标位置缺封面，但另一处已经有图：直接沿用，别为了补一张 cover.jpg
        # 去联网重抓（目录模式下尤其常见：内嵌早有，目录一直没有）。
        if mode == "folder":
            alt = state.get("embedded") or {}
        else:
            alt = state.get("folder") or {}
            if mode == "both" and not alt.get("exists"):
                alt = state.get("embedded") or {}
        if alt.get("exists") and alt.get("data"):
            new_data = alt["data"]
            note = f"沿用{'内嵌' if alt.get('from') == 'embedded' else '目录'}封面"

    if new_data:
        new_info = inspect_image(new_data)
        new_side = int(new_info.get("width") or 0)
        # 「覆盖已有更清晰的封面」开启时不比较清晰度，直接覆盖
        if (
            old_side and new_side and new_side <= old_side * 1.02
            and action != "force"
            and not conf.get("overwrite_clearer")
        ):
            new_data = None
            note = ""
        elif conf.get("require_square") and new_info and not is_square(new_info):
            new_data = None
            note = "非正方形，已跳过"

    if new_data is None and action == "compress":
        new_data = state.get("data")

    if new_data is None:
        if action == "compress" and not state.get("data"):
            return {"changed": False, "saved_bytes": 0, "message": "无封面可压缩"}
        return {"changed": False, "saved_bytes": 0, "message": note or "未找到更清晰的封面"}

    new_info = inspect_image(new_data) or {}

    # 压缩：超出边长或体积上限时重新编码；compress_max_side 为 0 表示「不压缩」
    final_data = new_data
    mime = "image/jpeg"
    compress_side = int(conf.get("compress_max_side", 1500))
    try:
        need_compress = (
            compress_side > 0
            and conf.get("compress_oversize", True)
            and (
                max(new_info.get("width", 0), new_info.get("height", 0))
                > compress_side
                or (
                    int(conf.get("max_kb", 2048)) > 0
                    and len(new_data) > int(conf.get("max_kb", 2048)) * 1024
                )
            )
        )
        if need_compress:
            final_data, mime = optimize_cover(
                new_data,
                max_side=compress_side,
                quality=int(conf.get("jpeg_quality", 92)),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("封面压缩失败（按原图写入）: %s", exc)

    changed = False
    write_folder, write_embed = write_targets(cover_mode(settings))
    if write_folder:
        written = _write_album_cover_file(album, final_data, root)
        changed = written is not None
    if write_embed:
        # 写入范围由动作本身决定：补全缺失只碰没有内嵌封面的曲目；
        # 升级/强制替换/压缩都视为「这批封面就是要生效」，已有内嵌一并重写。
        embed_all = action in ("upgrade", "force", "compress")
        embedded = _embed_cover(
            album["id"], final_data, mime, only_missing=not embed_all
        )
        changed = changed or embedded > 0

    saved = max(0, old_bytes - len(final_data))
    final_info = inspect_image(final_data) or {}
    message = note or (
        f"{final_info.get('width', '?')}×{final_info.get('height', '?')}"
    )
    if note.startswith("沿用") and final_info.get("width"):
        message = f"{note}（{final_info['width']}×{final_info.get('height') or final_info['width']}）"
    if saved:
        message += f"，节省 {round(saved / 1024)} KB"
    return {"changed": changed, "saved_bytes": saved, "message": message}


def _track_cover_action(track, actions: dict) -> str | None:
    """未归属专辑的曲目：只按曲目自身状态判断封面动作。"""
    if actions.get("cover_force"):
        return "force"
    if not track["has_cover"] and (
        actions.get("cover_missing") or actions.get("cover_upgrade")
    ):
        return "missing"
    if track["has_cover"] and actions.get("cover_upgrade"):
        return "upgrade"
    if track["has_cover"] and actions.get("cover_compress"):
        return "compress"
    return None


def process_track_cover(track, action: str, settings: dict) -> dict:
    """给未归属专辑的曲目单独抓内嵌封面。

    没有专辑可做交叉验证，因此严格依赖文件名解析出的歌名/艺术家：
    第一次按现有顺序搜，匹配度不足时换序再搜一次，两次都低于
    TRACK_COVER_MIN_MATCH 就跳过，不写任何封面。
    """
    conf = settings.get("cover", {})
    data = None
    mime = "image/jpeg"
    note = ""
    match_percent = None

    if action == "compress":
        import base64

        raw = get_cover_b64(track["path"])
        if not raw:
            return {"changed": False, "message": "无内嵌封面可压缩"}
        try:
            data = base64.b64decode(raw)
        except Exception:  # noqa: BLE001
            return {"changed": False, "message": "内嵌封面读取失败"}
        info = inspect_image(data) or {}
        max_kb = int(conf.get("max_kb", 2048))
        compress_side = int(conf.get("compress_max_side", 1500))
        if not (
            compress_side > 0
            and (
                max(int(info.get("width", 0)), int(info.get("height", 0))) > compress_side
                or (max_kb > 0 and len(data) > max_kb * 1024)
            )
        ):
            return {"changed": False, "message": "封面已符合压缩规则"}
    else:
        meta = {
            "title": track["title"],
            "artist": track["artist"],
            "album": track["album"],
        }
        scraped = scraper.scrape_with_priority(
            track["path"],
            meta,
            settings.get("sources"),
            retry_below=TRACK_COVER_MIN_MATCH,
        )
        if not scraped:
            return {"changed": False, "message": "正序/反序均未搜到结果，已跳过"}
        match_percent = int(scraped.get("_match_percent") or 0)
        if match_percent < TRACK_COVER_MIN_MATCH:
            return {
                "changed": False,
                "message": (
                    f"正序/反序最高匹配度 {match_percent}%，"
                    f"低于 {TRACK_COVER_MIN_MATCH}%，已跳过"
                ),
            }
        fetched = fetch_high_res_cover(
            scraped.get("_source") or "",
            scraped.get("_id") or "",
            int(conf.get("min_side", 1000)),
        )
        if fetched:
            data = fetched["data"]
            mime = fetched.get("mime") or "image/jpeg"
            note = f"{fetched.get('width')}×{fetched.get('height')}"
        elif scraped.get("_cover_data"):
            import base64

            try:
                data = base64.b64decode(scraped["_cover_data"])
            except Exception:  # noqa: BLE001
                data = None
            note = "刮削接口封面"

    if not data:
        return {"changed": False, "message": "没有可写入的封面"}

    # 与专辑封面共用压缩口径：超边长或超体积时重新编码
    final_data = data
    try:
        info = inspect_image(data) or {}
        max_kb = int(conf.get("max_kb", 2048))
        compress_side = int(conf.get("compress_max_side", 1500))
        if (
            compress_side > 0
            and conf.get("compress_oversize", True)
            and (
                max(int(info.get("width", 0)), int(info.get("height", 0))) > compress_side
                or (max_kb > 0 and len(data) > max_kb * 1024)
            )
        ):
            final_data, mime = optimize_cover(
                data,
                max_side=compress_side,
                quality=int(conf.get("jpeg_quality", 92)),
            )
            info = inspect_image(final_data) or info
            note = f"{info.get('width')}×{info.get('height')}"
    except Exception as exc:  # noqa: BLE001
        logger.warning("逐首封面压缩失败（按原图写入）: %s", exc)

    try:
        write_cover(track["path"], final_data, mime)
        update_track_metadata(track["id"], {"has_cover": 1})
    except Exception as exc:  # noqa: BLE001
        logger.warning("逐首内嵌封面写入失败 %s: %s", track["filename"], exc)
        return {"changed": False, "error": str(exc)}

    if match_percent is not None:
        note = f"{note}，匹配度 {match_percent}%"
    return {"changed": True, "message": note or "已写入内嵌封面"}


# --------------------------------------------------------------------------
# 标签 / 歌词处理
# --------------------------------------------------------------------------
def plan_tag_changes(track, scraped: dict | None, tag_settings: dict) -> dict:
    """计算需要写入的标签字段（只返回真正发生变化的字段）。"""
    current = {
        "title": track["title"] or "",
        "artist": track["artist"] or "",
        "album": track["album"] or "",
        "album_artist": track["album_artist"] or "",
        "year": track["year"] or "",
        "track_num": track["track_num"],
    }
    target = dict(current)

    if scraped and tag_settings.get("fill_missing", True):
        for key in ("title", "artist", "album", "album_artist", "year", "track_num"):
            if not str(current.get(key) or "").strip() and scraped.get(key):
                target[key] = scraped[key]

    normalize_ws = tag_settings.get("normalize_whitespace", True)
    normalize_sep = tag_settings.get("normalize_artist_sep", True)
    if normalize_ws or tag_settings.get("strip_junk_suffix", True):
        target["title"] = clean_title(
            target["title"], target["track_num"], tag_settings
        )
    if normalize_ws:
        target["album"] = clean_album(target["album"])
        target["year"] = normalize_year(target["year"])
    if normalize_ws or normalize_sep:
        separator = tag_settings.get("artist_separator", "、")
        target["artist"] = clean_artist(
            target["artist"], separator, normalize=normalize_ws
        )
        target["album_artist"] = clean_artist(
            target["album_artist"] or target["artist"],
            separator,
            normalize=normalize_ws,
        )

    if tag_settings.get("auto_track_number", True) and not target.get("track_num"):
        match = _LEADING_TRACK_RE.match(os.path.basename(track["filename"] or ""))
        if match:
            target["track_num"] = int(match.group(1))

    if not target.get("album_artist") and target.get("artist"):
        target["album_artist"] = target["artist"]

    changes = {}
    for key, value in target.items():
        old = current.get(key)
        if str(old or "").strip() == str(value or "").strip():
            continue
        if key == "track_num":
            try:
                if old is not None and int(old) == int(value):
                    continue
            except (TypeError, ValueError):
                pass
        changes[key] = value
    return changes


def _relink_track(track_id: int, artist: str, album: str, year=None) -> None:
    """标签里的艺术家/专辑变了之后，重建关联关系。"""
    library_id = get_current_library_id()
    new_artist_id = ensure_artist(artist, library_id=library_id) if artist else None
    new_album_id = None
    if album and new_artist_id:
        new_album_id = ensure_album(
            album, new_artist_id, year=year, library_id=library_id
        )
    update_track_metadata(
        track_id,
        {
            "artist_id": new_artist_id,
            "album_id": new_album_id,
            "track_artist": artist or None,
        },
    )


def normalize_actions(actions: dict) -> dict:
    """把破坏性动作与同类补全动作互斥：危险选项一旦勾选，对应「补全」自动失效。

    「清除全部内嵌元数据」最彻底：所有补全/删除动作都不再有意义，全部关掉。
    后端也做一次，避免前端漏判或直接调接口时出现「先清空再补回」的诡异结果。
    """
    result = dict(actions or {})
    if result.get("strip_tags"):
        for key in ("cover_missing", "cover_upgrade", "cover_compress", "cover_force",
                    "cover_remove", "tags", "lyrics", "lyrics_remove"):
            result[key] = False
        return result
    if result.get("cover_remove"):
        for key in ("cover_missing", "cover_upgrade", "cover_compress", "cover_force"):
            result[key] = False
    if result.get("lyrics_remove"):
        result["lyrics"] = False
    return result


def _needs_destructive(track, actions: dict, settings: dict) -> dict:
    """判断单首曲目需要哪些破坏性动作。"""
    write_folder, write_embed = write_targets(cover_mode(settings))
    return {
        "strip_tags": bool(actions.get("strip_tags")),
        "cover": bool(actions.get("cover_remove") and write_embed and track["has_cover"]),
        "lyrics": bool(actions.get("lyrics_remove") and track["has_lyrics"]),
    }


def _refresh_track_stat(track_id: int, path: str) -> None:
    """删完标签/封面后更新体积；故意不写 mtime。

    mtime 保持旧值，下一次「扫描曲库」才会认为文件有变化并重读标签；
    否则扫描会按 mtime+size 判定未变而跳过，曲库结构永远停在清理前。
    """
    try:
        stat = os.stat(path)
    except OSError:
        return
    get_db().execute(
        "UPDATE tracks SET size=? WHERE id=?",
        (stat.st_size, track_id),
    )


def remove_album_cover_file(album) -> bool:
    """删除专辑目录里的 cover.jpg，并清掉数据库记录的 cover_path。"""
    target_dir = album_track_dir(album)
    target = None
    if target_dir is not None:
        target = target_dir / ALBUM_COVER_FILENAME
    else:
        candidate = album_cover_path(album, get_library_root())
        # 只删规范文件名，避免误删用户自己放的 folder.jpg / front.jpg
        if candidate is not None and candidate.name.lower() == ALBUM_COVER_FILENAME:
            target = candidate

    removed = False
    if target is not None:
        try:
            if target.is_file():
                target.unlink()
                removed = True
        except OSError as exc:
            logger.warning("删除专辑封面失败 %s: %s", album["title"], exc)
            raise

    get_db().execute(
        "UPDATE albums SET cover_path=NULL, updated_at=? WHERE id=?",
        (time.time(), album["id"]),
    )
    return removed


def _needs_lyrics(track, actions: dict, lyric_settings: dict) -> bool:
    """歌词是否需要处理：缺失时看「自动补全」，已有歌词只看「覆盖已有歌词」。"""
    if not actions.get("lyrics"):
        return False
    if track["has_lyrics"]:
        return bool(lyric_settings.get("overwrite"))
    return bool(lyric_settings.get("fill_missing", True))


def process_track_metadata(track, actions: dict, settings: dict) -> dict:
    """处理单首曲目的标签 / 歌词 / 破坏性清理，返回 {changed, message}。"""
    actions = normalize_actions(actions)
    tag_settings = settings.get("tags", {})
    lyric_settings = settings.get("lyrics", {})
    notes = []
    wrote = False

    # ---- 破坏性清理优先执行，执行后本曲目不再做任何补全 ----
    if actions.get("strip_tags"):
        try:
            strip_metadata(track["path"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("清除内嵌元数据失败 %s: %s", track["filename"], exc)
            return {"changed": False, "error": str(exc)}
        update_track_metadata(
            track["id"],
            {
                "title": None,
                "artist": None,
                "album": None,
                "album_artist": None,
                "year": None,
                "track_num": None,
                "has_cover": 0,
                "has_lyrics": 0,
                # 清空后必须断开旧的艺术家/专辑关联，否则曲库预览还挂在原专辑下
                "artist_id": None,
                "album_id": None,
                "track_artist": None,
            },
        )
        _refresh_track_stat(track["id"], track["path"])
        recalc_pending(track["id"])
        try:
            from services.scan_service import _cleanup_orphaned_artists_albums

            _cleanup_orphaned_artists_albums(get_current_library_id())
        except Exception as exc:  # noqa: BLE001
            logger.debug("清理孤立专辑失败: %s", exc)
        return {"changed": True, "message": "已清除全部内嵌元数据"}

    del_state = _needs_destructive(track, actions, settings)
    if del_state["cover"]:
        try:
            if remove_cover(track["path"]):
                update_track_metadata(track["id"], {"has_cover": 0})
                wrote = True
                notes.append("删除内嵌封面")
        except Exception as exc:  # noqa: BLE001
            logger.warning("删除内嵌封面失败 %s: %s", track["filename"], exc)
            return {"changed": False, "error": str(exc)}

    if del_state["lyrics"]:
        try:
            write_lyrics(track["path"], "")
            update_track_metadata(track["id"], {"has_lyrics": 0})
            wrote = True
            notes.append("删除歌词")
        except Exception as exc:  # noqa: BLE001
            logger.warning("删除歌词失败 %s: %s", track["filename"], exc)
            return {"changed": False, "error": str(exc)}

    need_lyrics = _needs_lyrics(track, actions, lyric_settings)
    missing_core = not (track["title"] or "").strip() or not (track["artist"] or "").strip()

    scraped = None
    meta = {
        "title": track["title"],
        "artist": track["artist"],
        "album": track["album"],
    }
    if actions.get("tags") or need_lyrics or missing_core:
        scraped = scraper.scrape_with_priority(
            track["path"], meta, settings.get("sources")
        )

    # Apple Music 不提供歌词：首选音源命中但缺歌词时，按剩余音源顺序补齐
    lyrics_text = (scraped or {}).get("lyrics") or ""
    if need_lyrics and not lyrics_text:
        lyrics_text = (
            scraper.fetch_lyrics(track["path"], meta, settings.get("sources")) or ""
        )

    changed_fields = {}
    if actions.get("tags"):
        changed_fields = plan_tag_changes(track, scraped, tag_settings)

    if changed_fields:
        try:
            write_metadata(track["path"], changed_fields)
            wrote = True
            update_track_metadata(track["id"], changed_fields)
            if changed_fields.get("artist") or changed_fields.get("album"):
                _relink_track(
                    track["id"],
                    changed_fields.get("artist") or track["artist"],
                    changed_fields.get("album") or track["album"],
                    year=changed_fields.get("year") or track["year"],
                )
            recalc_pending(track["id"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("写入标签失败 %s: %s", track["filename"], exc)
            return {"changed": False, "error": str(exc)}

    lyrics_written = False
    if need_lyrics and lyrics_text:
        try:
            write_lyrics(track["path"], lyrics_text)
            update_track_metadata(track["id"], {"has_lyrics": 1})
            lyrics_written = True
            wrote = True
        except Exception as exc:  # noqa: BLE001
            logger.warning("写入歌词失败 %s: %s", track["filename"], exc)

    if changed_fields:
        notes.append("标签 " + "、".join(changed_fields.keys()))
    if lyrics_written:
        notes.append("歌词")
    return {"changed": wrote, "message": "、".join(notes) or "无需改动"}


# --------------------------------------------------------------------------
# 计划与执行
# --------------------------------------------------------------------------
def build_plan(scope: dict, actions: dict, settings: dict,
               library_id: int | None = None, progress=None) -> dict:
    """生成刷洗预览：涉及多少专辑/曲目、预计可省多少空间。"""
    library_id = _library_id_or_current(library_id)
    albums, tracks = resolve_scope(scope, library_id)
    root = get_library_root()
    actions = normalize_actions(actions)
    whole_albums = (scope or {}).get("mode") != "tracks"

    cover_targets = []
    saved_estimate = 0
    max_kb = int(settings.get("cover", {}).get("max_kb", 2048))
    compress_side = int(settings.get("cover", {}).get("compress_max_side", 1500))
    # 目录封面模式下，如果曲目直接躺在音乐库根目录，本次不碰封面
    blocked = cover_blocked(settings, library_id)

    cover_loop = (not blocked and any(actions.get(k) for k in (
        "cover_missing", "cover_upgrade", "cover_compress", "cover_force")))
    track_loop = any(actions.get(k) for k in (
        "tags", "lyrics", "cover_remove", "lyrics_remove", "strip_tags"))

    write_folder, write_embed = write_targets(cover_mode(settings))
    # 未归属专辑的曲目没有专辑封面目标：内嵌模式下按单曲逐首抓，目录模式没有可靠落点，跳过。
    track_cover_targets = []
    if cover_loop and write_embed:
        for track in tracks:
            if track["album_id"]:
                continue
            action = _track_cover_action(track, actions)
            if action:
                track_cover_targets.append((track, action))

    # 先给出总步数，前端按「已扫描 / 总数」显示进度；每处理一条回报一次
    total_units = (
        (len(albums) if cover_loop else 0)
        + len(track_cover_targets)
        + (len(tracks) if track_loop else 0)
    )
    done_units = 0

    def report(phase, processed=None, total=None):
        if not progress:
            return
        progress(phase, done_units if processed is None else processed,
                 total_units if total is None else total)

    report("scan", 0)

    if cover_loop:
        for album in albums:
            state = current_album_cover(album, root, cover_mode(settings))
            action = _needs_cover_action(album, state, actions, settings)
            if action:
                cover_targets.append(
                    {
                        "album_id": album["id"],
                        "title": album["title"],
                        "artist": album["artist_name"] or "未知艺术家",
                        "action": action,
                        "cover_side": (state.get("info") or {}).get("width") or 0,
                    }
                )
                info = state.get("info") or {}
                if (
                    info.get("width")
                    and compress_side > 0
                    and settings.get("cover", {}).get("compress_oversize", True)
                ):
                    kb = len(state.get("data") or b"") / 1024
                    if max_kb > 0 and (kb > max_kb or info["width"] > compress_side):
                        saved_estimate += int(
                            max(0, len(state.get("data") or b"") - max_kb * 1024)
                        )
            done_units += 1
            if done_units % 5 == 0 or done_units >= total_units:
                report("scan")

    # 逐首封面候选只做本地判断，不联网；统一计入已扫描
    if track_cover_targets:
        done_units += len(track_cover_targets)
        report("scan")

    # 删除目录封面：只在「整张专辑都在范围内」时删 cover.jpg，
    # 单曲范围下删专辑封面会波及没勾选的曲目，不做。
    folder_cover_albums = []
    if actions.get("cover_remove"):
        if write_folder and whole_albums:
            for album in albums:
                target_dir = album_track_dir(album)
                if target_dir is None:
                    continue
                if (target_dir / ALBUM_COVER_FILENAME).is_file():
                    folder_cover_albums.append(album)

    track_targets = []
    track_plan_items = []
    destructive_stats = {"cover": 0, "lyrics": 0, "strip": 0}
    if track_loop:
        for track in tracks:
            del_state = _needs_destructive(track, actions, settings)
            need_tags = bool(actions.get("tags")) and (
                not (track["title"] or "").strip()
                or not (track["artist"] or "").strip()
                or track["pending"]
            )
            need_lyrics = _needs_lyrics(track, actions, settings.get("lyrics", {}))
            if not (need_tags or need_lyrics or del_state["strip_tags"]
                    or del_state["cover"] or del_state["lyrics"]):
                done_units += 1
                if done_units % 10 == 0 or done_units >= total_units:
                    report("scan")
                continue
            track_targets.append(track["id"])

            labels = []
            if del_state["strip_tags"]:
                labels.append("清空内嵌")
                destructive_stats["strip"] += 1
            if del_state["cover"]:
                labels.append("删封面")
                destructive_stats["cover"] += 1
            if del_state["lyrics"]:
                labels.append("删歌词")
                destructive_stats["lyrics"] += 1
            if need_tags:
                labels.append("标签")
            if need_lyrics:
                labels.append("歌词")

            if del_state["strip_tags"]:
                action_key = "strip"
            elif labels == ["删封面", "删歌词"]:
                action_key = "cover_lyrics_remove"
            elif labels == ["删封面"]:
                action_key = "cover_remove"
            elif labels == ["删歌词"]:
                action_key = "lyrics_remove"
            elif need_tags and need_lyrics:
                action_key = "tags_lyrics"
            elif need_tags:
                action_key = "tags"
            else:
                action_key = "lyrics"

            track_plan_items.append(
                {
                    "kind": "track",
                    "action": action_key,
                    "label": "+".join(labels),
                    "track_id": track["id"],
                    "artist": track["artist"] or "未知艺术家",
                    "title": track["title"] or track["filename"] or "未知曲目",
                    "cover_side": 0,
                }
            )
            done_units += 1
            if done_units % 10 == 0 or done_units >= total_units:
                report("scan")

    # 受影响的曲目范围：只有写内嵌封面才会重写专辑内每首歌；
    # 目录模式只落一张 cover.jpg，不能把整张专辑的曲目都算成「会改写音频」。
    cover_album_ids = {c["album_id"] for c in cover_targets} if write_embed else set()
    # 真正会写内嵌封面的曲目 = 封面目标专辑内曲目 + 未归属专辑但逐首抓封面的曲目
    cover_embed_count = sum(1 for t in tracks if t["album_id"] in cover_album_ids)
    cover_embed_count += len(track_cover_targets)
    # 未归属专辑、本次按单曲逐首尝试抓封面的曲目数
    cover_albumless_tracks = len(track_cover_targets)
    track_cover_ids = {track["id"] for track, _ in track_cover_targets}
    target_ids = set(track_targets)
    affected = {
        t["id"]: t
        for t in tracks
        if t["album_id"] in cover_album_ids
        or t["id"] in target_ids
        or t["id"] in track_cover_ids
    }
    tagged = sum(1 for t in affected.values() if tag_complete(t))
    # 专辑范围：被改写/新增 cover.jpg 的专辑、要删目录封面的专辑，以及曲目级目标所属专辑
    affected_album_ids = {t["album_id"] for t in affected.values() if t["album_id"]}
    if write_folder:
        affected_album_ids |= {c["album_id"] for c in cover_targets}
    affected_album_ids |= {a["id"] for a in folder_cover_albums}

    # 统一处理清单：封面目标（按专辑）+ 标签/歌词目标（按曲目），供预览与「查看全部」共用。
    # 前端按 plan_total 判断是否显示按钮，避免把「HTML 字符串长度」当成条目数。
    plan_items = [
        {
            "kind": "cover",
            "action": c["action"],
            "album_id": c["album_id"],
            "artist": c["artist"],
            "title": c["title"],
            "cover_side": c.get("cover_side") or 0,
        }
        for c in cover_targets
    ] + [
        {
            "kind": "track_cover",
            "action": "track_cover",
            "label": "逐首封面",
            "track_id": track["id"],
            "artist": track["artist"] or "未知艺术家",
            "title": track["title"] or track["filename"] or "未知曲目",
            "cover_side": 0,
        }
        for track, _ in track_cover_targets
    ] + [
        {
            "kind": "cover",
            "action": "delete",
            "label": "删目录封面",
            "album_id": a["id"],
            "artist": a["artist_name"] or "未知艺术家",
            "title": a["title"],
            "cover_side": 0,
        }
        for a in folder_cover_albums
    ] + track_plan_items

    # 按动作分组统计完整清单（不随 plan_items 截断而失真）
    plan_counts: dict = {}
    for item in plan_items:
        plan_counts[item["action"]] = plan_counts.get(item["action"], 0) + 1
    track_actions = {"tags", "lyrics", "tags_lyrics", "cover_remove",
                     "lyrics_remove", "cover_lyrics_remove", "strip"}
    tag_tracks = sum(n for a, n in plan_counts.items() if a in track_actions)
    report("done", total_units, total_units)

    return {
        "albums": len(cover_targets),
        "tracks": len(track_targets),
        "total_steps": len(plan_items),
        # 受影响范围：曲目数（覆盖到的专辑数），以及其中已有完整标签的曲目数
        "affected_tracks": len(affected),
        "affected_albums": len(affected_album_ids),
        "affected_tagged": tagged,
        "affected_tags_incomplete": len(affected) - tagged,
        # 封面写入拆成两处：目录 cover.jpg 张数 / 需要重写内嵌的曲目数
        "cover_folder_writes": len(cover_targets) if write_folder else 0,
        "cover_embed_tracks": cover_embed_count,
        # 选了内嵌封面、但曲目还没归属专辑，本次刷不到封面的曲目数
        "cover_albumless_tracks": cover_albumless_tracks,
        # 只做标签/歌词/删除的曲目数，便于预览把「单曲」和「目录封面」分开列
        "tag_tracks": tag_tracks,
        "saved_bytes_estimate": saved_estimate,
        "cover_mode": cover_mode(settings),
        "cover_blocked": blocked,
        # 破坏性动作的命中数量：删内嵌封面 / 删歌词 / 清空内嵌 / 删目录 cover.jpg
        "destructive": {**destructive_stats, "album_covers": len(folder_cover_albums)},
        "plan_samples": plan_items[:8],
        "plan_total": len(plan_items),
        "plan_counts": plan_counts,
        # 完整清单供「查看全部」使用；只在超出上限时截断并告知
        "plan_items": plan_items[:MAX_PLAN_ITEMS],
        "plan_truncated": len(plan_items) > MAX_PLAN_ITEMS,
        "scope": {
            "albums": len(albums),
            "tracks": len(tracks),
        },
    }


def measure_tracks_bytes(tracks: list) -> dict:
    """统计一批曲目文件的真实体积：只做 stat，不读文件内容。

    不能直接 SUM(tracks.size) —— 写内嵌封面会改变文件大小，
    而 size 列要等下次扫描才刷新，任务结束时的库值仍可能是旧的。
    入参可能是 sqlite3.Row 或 dict，统一按 key 取值。
    """
    started = time.monotonic()
    total = 0
    measured = 0
    missing = 0
    for track in tracks or []:
        try:
            path = track["path"]
        except (KeyError, IndexError, TypeError):
            path = ""
        if not path:
            missing += 1
            continue
        try:
            total += os.path.getsize(path)
            measured += 1
        except OSError:
            missing += 1
    return {
        "bytes": total,
        "files": measured,
        "missing": missing,
        "seconds": round(time.monotonic() - started, 2),
    }


def fmt_bytes(size: int) -> str:
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def run_wash(job, scope: dict, actions: dict, settings: dict,
             library_id: int | None = None) -> dict:
    """刷洗任务主体（在后台线程 + 应用上下文中执行）。"""
    library_id = _library_id_or_current(library_id)
    albums, tracks = resolve_scope(scope, library_id)
    root = get_library_root()
    actions = normalize_actions(actions)
    whole_albums = (scope or {}).get("mode") != "tracks"

    cover_targets = []
    blocked = cover_blocked(settings, library_id)
    write_folder, write_embed = write_targets(cover_mode(settings))
    cover_loop = not blocked and any(
        actions.get(k) for k in
        ("cover_missing", "cover_upgrade", "cover_compress", "cover_force")
    )
    if blocked:
        job.log(
            f"封面模式：目录封面；{blocked['reason']}，本次跳过封面拉取与写入",
            level="warning",
        )
    if cover_loop:
        for album in albums:
            state = current_album_cover(album, root, cover_mode(settings))
            action = _needs_cover_action(album, state, actions, settings)
            if action:
                cover_targets.append((album, action))

    # 未归属专辑的曲目：内嵌模式按单曲逐首抓；目录模式没有可靠落点，不写。
    track_cover_targets = []
    if cover_loop and write_embed:
        for track in tracks:
            if track["album_id"]:
                continue
            action = _track_cover_action(track, actions)
            if action:
                track_cover_targets.append((track, action))

    # 删除目录封面：只在整张专辑都在范围内时删 cover.jpg（单曲范围不波及其他曲目）
    folder_cover_albums = []
    if actions.get("cover_remove"):
        if write_folder and whole_albums:
            for album in albums:
                target_dir = album_track_dir(album)
                if target_dir is None:
                    continue
                if (target_dir / ALBUM_COVER_FILENAME).is_file():
                    folder_cover_albums.append(album)
        if not write_folder:
            job.log("封面模式不含目录封面，本次只删除内嵌封面", level="warning")

    track_targets = []
    if any(actions.get(k) for k in
           ("tags", "lyrics", "cover_remove", "lyrics_remove", "strip_tags")):
        for track in tracks:
            del_state = _needs_destructive(track, actions, settings)
            need_tags = bool(actions.get("tags")) and (
                not (track["title"] or "").strip()
                or not (track["artist"] or "").strip()
                or track["pending"]
            )
            need_lyrics = _needs_lyrics(track, actions, settings.get("lyrics", {}))
            if (need_tags or need_lyrics or del_state["strip_tags"]
                    or del_state["cover"] or del_state["lyrics"]):
                track_targets.append(track)

    job.set_total(
        len(cover_targets) + len(track_cover_targets)
        + len(folder_cover_albums) + len(track_targets)
    )
    job.log(
        f"范围解析完成：专辑 {len(albums)} 张，曲目 {len(tracks)} 首；"
        f"待处理专辑封面 {len(cover_targets)} 张、逐首封面 {len(track_cover_targets)} 首、"
        f"删除目录封面 {len(folder_cover_albums)} 张、曲目 {len(track_targets)} 首"
    )

    # 体积对比口径：本次真正会被写入的曲目（封面按专辑生效，专辑内每首都可能被重写），
    # 不含生成的 cover.jpg，否则内嵌变大与目录新增文件会互相抵消，看不出真实变化。
    affected: dict[int, dict] = {t["id"]: t for t in track_targets}
    affected.update({track["id"]: track for track, _ in track_cover_targets})
    cover_album_ids = {album["id"] for album, _ in cover_targets}
    cover_album_ids |= {album["id"] for album in folder_cover_albums}
    if cover_album_ids:
        for track in tracks:
            if track["album_id"] in cover_album_ids:
                affected.setdefault(track["id"], track)
    before = measure_tracks_bytes(list(affected.values()))
    if before["files"]:
        job.log(
            f"体积基线：{before['files']} 首共 {fmt_bytes(before['bytes'])}"
            f"（统计耗时 {before['seconds']} 秒）"
        )

    if not cover_targets and not track_cover_targets and not folder_cover_albums and not track_targets:
        job.set_message("没有需要刷洗的内容")
        return {"message": "没有需要刷洗的内容"}

    skipped_tracks: list[dict] = []
    failed_tracks: list[dict] = []
    tracks_by_album: dict[int, list[dict]] = {}
    for track in tracks:
        if track["album_id"]:
            tracks_by_album.setdefault(track["album_id"], []).append(track)

    def _remember(bucket: list[dict], track: dict, reason: str) -> None:
        # 只留够用的排查信息，避免 job.detail 膨胀
        if len(bucket) >= 500:
            return

        def _value(key):
            # tracks 可能来自 sqlite3.Row（没有 .get），也可能已经是 dict
            try:
                return track[key]
            except (KeyError, IndexError, TypeError):
                return None

        bucket.append(
            {
                "id": _value("id"),
                "filename": _value("filename"),
                "title": _value("title"),
                "album": _value("album"),
                "reason": (reason or "")[:120],
            }
        )

    for index, album in enumerate(folder_cover_albums, start=1):
        if job.cancel_event.is_set():
            break
        try:
            removed = remove_album_cover_file(album)
            if removed:
                job.bump("succeeded")
                job.log(
                    f"[删除封面 {index}/{len(folder_cover_albums)}] "
                    f"{album['artist_name'] or '未知'} - {album['title']}：已删除 cover.jpg"
                )
            else:
                job.bump("skipped")
        except Exception as exc:  # noqa: BLE001
            job.bump("failed")
            job.log(f"删除目录封面失败：{album['title']} - {exc}", level="error")
            for track in tracks_by_album.get(album["id"], []):
                _remember(failed_tracks, track, f"删除目录封面失败：{exc}")
        finally:
            job.bump("processed")
            commit()

    for index, (album, action) in enumerate(cover_targets, start=1):
        if job.cancel_event.is_set():
            break
        try:
            result = process_album_cover(album, action, actions, settings)
            if result.get("changed"):
                job.bump("succeeded")
            else:
                job.bump("skipped")
            job.bytes_saved += int(result.get("saved_bytes") or 0)
            job.log(
                f"[封面 {index}/{len(cover_targets)}] {album['artist_name'] or '未知'} - "
                f"{album['title']}：{result.get('message')}"
            )
        except Exception as exc:  # noqa: BLE001
            job.bump("failed")
            job.log(f"封面处理失败：{album['title']} - {exc}", level="error")
            for track in tracks_by_album.get(album["id"], []):
                _remember(failed_tracks, track, f"专辑封面处理失败：{exc}")
        finally:
            job.bump("processed")
            commit()

    for index, (track, action) in enumerate(track_cover_targets, start=1):
        if job.cancel_event.is_set():
            break
        try:
            result = process_track_cover(track, action, settings)
            if result.get("error"):
                job.bump("failed")
                _remember(failed_tracks, track, result["error"])
                job.log(
                    f"逐首封面失败：{track['filename']} - {result['error']}",
                    level="error",
                )
            elif result.get("changed"):
                job.bump("succeeded")
                job.log(
                    f"[逐首封面 {index}/{len(track_cover_targets)}] "
                    f"{track['filename']}：{result.get('message')}"
                )
            else:
                job.bump("skipped")
                _remember(skipped_tracks, track, result.get("message") or "未找到高匹配封面")
                job.log(
                    f"[逐首封面 {index}/{len(track_cover_targets)}] "
                    f"{track['filename']}：{result.get('message') or '已跳过'}"
                )
        except Exception as exc:  # noqa: BLE001
            job.bump("failed")
            _remember(failed_tracks, track, str(exc))
            job.log(f"逐首封面失败：{track['filename']} - {exc}", level="error")
        finally:
            job.bump("processed")
            if index % 5 == 0:
                commit()

    for index, track in enumerate(track_targets, start=1):
        if job.cancel_event.is_set():
            break
        try:
            result = process_track_metadata(track, actions, settings)
            if result.get("error"):
                job.bump("failed")
                _remember(failed_tracks, track, result["error"])
                job.log(f"标签处理失败：{track['filename']} - {result['error']}", level="error")
            elif result.get("changed"):
                job.bump("succeeded")
                job.log(f"[曲目 {index}/{len(track_targets)}] {track['filename']}：{result.get('message')}")
            else:
                job.bump("skipped")
                _remember(skipped_tracks, track, result.get("message") or "无需改动")
        except Exception as exc:  # noqa: BLE001
            job.bump("failed")
            _remember(failed_tracks, track, str(exc))
            job.log(f"曲目处理失败：{track['filename']} - {exc}", level="error")
        finally:
            job.bump("processed")
            if index % 10 == 0:
                commit()

    commit()
    summary = (
        f"刷洗完成：成功 {job.succeeded}，跳过 {job.skipped}，失败 {job.failed}"
    )

    # 结束后重新量一次真实体积（按 id 回查最新路径，防止中途改名/移动）
    delta = 0
    after = {"bytes": 0, "files": 0, "missing": 0, "seconds": 0.0}
    if affected:
        try:
            fresh = get_tracks_by_ids(list(affected.keys()))
            after = measure_tracks_bytes(fresh)
            delta = after["bytes"] - before["bytes"]
            with job._lock:  # noqa: SLF001 —— 与 job.log 相同的内部锁
                job.detail["bytes_before"] = before["bytes"]
                job.detail["bytes_after"] = after["bytes"]
                job.detail["bytes_delta"] = delta
                job.detail["bytes_files"] = after["files"] or before["files"]
                job.detail["bytes_measure_seconds"] = round(
                    before["seconds"] + after["seconds"], 2
                )
            if delta > 0:
                summary += f"，体积 {fmt_bytes(before['bytes'])} → {fmt_bytes(after['bytes'])}（增加 {fmt_bytes(delta)}）"
            elif delta < 0:
                summary += f"，体积 {fmt_bytes(before['bytes'])} → {fmt_bytes(after['bytes'])}（减少 {fmt_bytes(-delta)}）"
            else:
                summary += f"，体积 {fmt_bytes(after['bytes'])} 无变化"
            job.log(
                f"体积对比：{fmt_bytes(before['bytes'])} → {fmt_bytes(after['bytes'])}，"
                f"差 {fmt_bytes(abs(delta))}，统计耗时 {job.detail['bytes_measure_seconds']} 秒"
            )
        except Exception:  # noqa: BLE001 —— 体积对比失败不影响任务结果
            logger.debug("体积对比失败", exc_info=True)

    if job.cancel_event.is_set():
        summary = "任务已取消：" + summary
    job.set_message(summary)
    try:
        add_op_log(
            __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "wash",
            summary,
            library_id=library_id,
        )
        commit()
    except Exception:  # noqa: BLE001
        logger.debug("写入刷洗日志失败", exc_info=True)
    if blocked:
        # 交给前端弹窗询问：是否现在做曲库目录结构整理
        with job._lock:  # noqa: SLF001 —— 与 job.log 相同的内部锁
            job.detail["cover_skipped"] = blocked
            job.detail["suggest_organize"] = True
    # run_job 会用返回值整体替换 job.detail，所以体积对比要带回去
    detail = {
        "message": summary,
        "cover_blocked": blocked,
        # 供前端「跳过 / 异常」两个队列使用：队列里可以直接挑单曲手动刮削或再刷一次
        "skipped_tracks": skipped_tracks,
        "failed_tracks": failed_tracks,
    }
    for key in ("bytes_before", "bytes_after", "bytes_delta", "bytes_files",
                "bytes_measure_seconds", "cover_skipped", "suggest_organize"):
        if key in job.detail:
            detail[key] = job.detail[key]
    return detail