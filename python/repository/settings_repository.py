"""
应用级设置仓库（JSON 键值）

用于存放大陆规范化的刮削/刷洗参数。所有设置以 JSON 存在 app_settings 表，
读取时与内置默认值做「深度合并」，因此后续新增字段不需要迁移数据库。
"""

import copy
import json
import logging
import time

from models.db import get_db

logger = logging.getLogger("tunetree")

SETTINGS_KEY = "studio"

# 默认设置：字段命名与前端表单一一对应。
# 说明（大陆用语）：
#   min_side     封面首选边长（像素）：优先按该分辨率取图，音源没有该档位时向下顺延；0 表示取音源可拉取的最高分辨率
#   max_kb       封面体积上限（KB），0 表示不限制
#   require_square 仅接受接近正方形的封面（宽高比 0.9 ~ 1.1）
STUDIO_DEFAULTS = {
    "cover": {
        "min_side": 1000,
        "max_kb": 2048,
        "require_square": True,
        "overwrite_clearer": False,
        "compress_oversize": True,
        "compress_max_side": 1500,
        "jpeg_quality": 92,
        "embed_missing": True,
        "sync_folder_cover": True,
    },
    "lyrics": {
        "fill_missing": True,
        "overwrite": False,
    },
    "tags": {
        "fill_missing": True,
        "normalize_whitespace": True,
        "normalize_artist_sep": True,
        "strip_junk_suffix": True,
        "auto_track_number": True,
        "artist_separator": "、",
    },
    "sources": ["apple", "qq", "cloud", "kugou"],
    # 刷洗元数据（手动）独立参数：与刮削中心互不联动
    "wash": {
        "cover": {
            "min_side": 1000,
            "max_kb": 2048,
            "require_square": True,
            "compress_oversize": True,
            "compress_max_side": 1500,
            "jpeg_quality": 92,
            "embed_missing": True,
            "sync_folder_cover": True,
        },
        "lyrics": {"fill_missing": True, "overwrite": False},
        "tags": {
            "fill_missing": True,
            "normalize_whitespace": True,
            "normalize_artist_sep": True,
            "strip_junk_suffix": True,
            "auto_track_number": True,
            "artist_separator": "、",
        },
        "sources": ["apple", "qq", "cloud", "kugou"],
    },
    "auto": {
        "enabled": False,
        "interval_minutes": 15,
        "watch_dirs": [],
        "on_new_file": {"scan": True, "scrape": False},
        "cooldown_minutes": 30,
    },
}

# 允许的音源标识（顺序即默认优先级：Apple Music 首选）
VALID_SOURCES = ("apple", "qq", "cloud", "kugou")


def deep_merge(base: dict, patch: dict) -> dict:
    """递归合并 dict；列表与标量整体覆盖。"""
    result = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def get_setting(key: str, default=None):
    row = (
        get_db()
        .execute("SELECT value FROM app_settings WHERE key=?", (key,))
        .fetchone()
    )
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, ValueError):
        logger.warning("设置项 %s 不是合法 JSON，已按默认值处理", key)
        return default


def set_setting(key: str, value) -> None:
    db = get_db()
    db.execute(
        "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, json.dumps(value, ensure_ascii=False), time.time()),
    )
    db.commit()


def _sanitize_settings(raw: dict) -> dict:
    """把前端传入的设置收敛到合法范围，避免异常值影响后续任务。"""
    merged = deep_merge(STUDIO_DEFAULTS, raw or {})

    cover = merged["cover"]
    cover["min_side"] = _clamp_int(cover.get("min_side"), 0, 4000, 1000)
    cover["max_kb"] = _clamp_int(cover.get("max_kb"), 0, 20480, 2048)
    # 压缩统一跟随「封面首选边长」：不再单独设压缩档，避免与首选边长重复
    cover["compress_max_side"] = cover["min_side"]
    cover["compress_oversize"] = cover["min_side"] > 0
    # 「最高」即不压缩：体积上限不再单独设限，统一按「不限制」落库
    if cover["min_side"] <= 0:
        cover["max_kb"] = 0
    cover["jpeg_quality"] = _clamp_int(cover.get("jpeg_quality"), 60, 100, 92)
    cover.pop("replace_when_better", None)
    for flag in (
        "require_square",
        "overwrite_clearer",
        "compress_oversize",
        "embed_missing",
        "sync_folder_cover",
    ):
        cover[flag] = bool(cover.get(flag))

    auto = merged["auto"]
    auto["interval_minutes"] = _clamp_int(auto.get("interval_minutes"), 1, 1440, 15)
    auto["cooldown_minutes"] = _clamp_int(
        auto.get("cooldown_minutes"), 1, 1440, 30
    )
    auto["enabled"] = bool(auto.get("enabled"))

    dirs = []
    for item in auto.get("watch_dirs") or []:
        if isinstance(item, str):
            path, enabled = item, True
        elif isinstance(item, dict):
            path, enabled = item.get("path", ""), bool(item.get("enabled", True))
        else:
            continue
        path = str(path or "").strip()
        if path and path not in [d["path"] for d in dirs]:
            dirs.append({"path": path, "enabled": enabled})
    auto["watch_dirs"] = dirs
    # 新文件自动刷洗已下线：自动监视只负责入库与自动刮削，刷洗始终手动触发
    auto["on_new_file"] = {
        "scan": bool((auto.get("on_new_file") or {}).get("scan", True)),
        "scrape": bool((auto.get("on_new_file") or {}).get("scrape")),
    }

    sources = _sanitize_sources(merged.get("sources"))
    merged["sources"] = sources

    # 刷洗独立参数：封面 / 标签 / 歌词 / 音源各自收敛
    wash = merged["wash"]
    wash_cover = wash.get("cover") or {}
    wash_cover["min_side"] = _clamp_int(wash_cover.get("min_side"), 0, 4000, 1000)
    wash_cover["max_kb"] = _clamp_int(wash_cover.get("max_kb"), 0, 20480, 2048)
    wash_cover["compress_max_side"] = wash_cover["min_side"]
    wash_cover["compress_oversize"] = wash_cover["min_side"] > 0
    if wash_cover["min_side"] <= 0:
        wash_cover["max_kb"] = 0
    wash_cover["jpeg_quality"] = _clamp_int(wash_cover.get("jpeg_quality"), 60, 100, 92)
    for flag in (
        "require_square",
        "compress_oversize",
        "embed_missing",
        "sync_folder_cover",
    ):
        wash_cover[flag] = bool(wash_cover.get(flag))
    wash["cover"] = wash_cover
    wash["sources"] = _sanitize_sources(wash.get("sources"))
    wash_tags = wash.get("tags") or {}
    wash_tags["fill_missing"] = bool(wash_tags.get("fill_missing"))
    wash_tags["normalize_whitespace"] = bool(wash_tags.get("normalize_whitespace"))
    wash_tags["normalize_artist_sep"] = bool(wash_tags.get("normalize_artist_sep"))
    wash_tags["strip_junk_suffix"] = bool(wash_tags.get("strip_junk_suffix"))
    wash_tags["auto_track_number"] = bool(wash_tags.get("auto_track_number"))
    wash_sep = wash_tags.get("artist_separator") or "、"
    wash_tags["artist_separator"] = wash_sep if wash_sep in ("、", "/", ",", "&") else "、"
    wash["tags"] = wash_tags
    wash_lyrics = wash.get("lyrics") or {}
    wash_lyrics["fill_missing"] = bool(wash_lyrics.get("fill_missing"))
    wash_lyrics["overwrite"] = bool(wash_lyrics.get("overwrite"))
    wash["lyrics"] = wash_lyrics

    sep = merged["tags"].get("artist_separator") or "、"
    if sep not in ("、", "/", ",", "&"):
        sep = "、"
    merged["tags"]["artist_separator"] = sep

    return merged


def _sanitize_sources(raw) -> list:
    """音源顺序收敛：只保留合法音源，并补齐缺失项（Apple Music 缺失时整体重置）。"""
    sources = [s for s in (raw or []) if s in VALID_SOURCES]
    if "apple" not in sources:
        return list(VALID_SOURCES)
    for src in VALID_SOURCES:
        if src not in sources:
            sources.append(src)
    return sources


def _clamp_int(value, low, high, default):
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def get_studio_settings() -> dict:
    return _sanitize_settings(get_setting(SETTINGS_KEY, {}) or {})


def save_studio_settings(patch: dict) -> dict:
    """合并保存并返回最终生效的设置。"""
    merged = deep_merge(get_studio_settings(), patch or {})
    sanitized = _sanitize_settings(merged)
    set_setting(SETTINGS_KEY, sanitized)
    return sanitized


# ── 通用键值读取（TTML 歌词服务等少量运行期配置用）─────────────────
# 说明：本模块统一以 JSON 文本存值，get_setting 会自动解码；
# 这里的 get_settings 用于按前缀批量取字符串，供不关心类型的调用方使用。
DEFAULTS: dict[str, str] = {}


def get_settings(prefix: str = "") -> dict[str, str]:
    if prefix:
        rows = (
            get_db()
            .execute(
                "SELECT key, value FROM app_settings WHERE key LIKE ?", (prefix + "%",)
            )
            .fetchall()
        )
    else:
        rows = get_db().execute("SELECT key, value FROM app_settings").fetchall()

    result: dict[str, str] = {}
    for row in rows:
        value = row["value"]
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            pass
        result[row["key"]] = "" if value is None else str(value)
    return result