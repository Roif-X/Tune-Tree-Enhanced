"""
库外单文件处理

有些歌曲并不在音乐库目录里（下载目录、临时文件夹、移动硬盘的零散文件），
但又需要单独刮削封面/歌词或规范标签。这里提供不依赖数据库的「单文件」处理：
直接读取文件标签 → 按音源顺序匹配 → 写回标签/封面/歌词。

文件不会入库，也不会移动位置；是否在文件所在目录额外保存 cover.jpg 由用户选择。
"""

import base64
import logging
import re
from pathlib import Path

from services.cover_service import fetch_high_res_cover, inspect_image
from services.metadata_scraper import MetadataScraper
from services.scan_service import AUDIO_EXTS
from services.wash_service import SOURCE_NAMES, plan_tag_changes
from utils.metadata import (
    get_cover_b64,
    read_metadata,
    write_cover,
    write_lyrics,
    write_metadata,
)

logger = logging.getLogger("tunetree")
scraper = MetadataScraper()

_LEADING_TRACK_RE = re.compile(r"^\s*0*(\d{1,3})\s*[.\-、_]\s*")


def _resolve_path(raw) -> Path:
    path = str(raw or "").strip().strip('"').strip("'")
    if not path:
        raise ValueError("请填写文件路径")
    try:
        target = Path(path).expanduser()
    except OSError as exc:
        raise ValueError(f"路径无法解析：{exc}") from exc
    if not target.exists():
        raise ValueError("文件不存在，请检查路径")
    if not target.is_file():
        raise ValueError("请选择单个音频文件，而不是目录")
    if target.suffix.lower() not in AUDIO_EXTS:
        raise ValueError(
            f"不支持的音频格式：{target.suffix or '（无扩展名）'}，"
            f"支持 {'、'.join(sorted(e.lstrip('.') for e in AUDIO_EXTS))}"
        )
    return target


def inspect_file(raw) -> dict:
    """读取库外文件的标签与封面情况，供页面预览。"""
    target = _resolve_path(raw)
    meta = read_metadata(str(target))
    cover_side = 0
    data_url = get_cover_b64(str(target))
    if data_url and "," in data_url:
        try:
            info = inspect_image(base64.b64decode(data_url.split(",", 1)[1]))
            cover_side = int(info.get("width") or 0)
        except Exception:  # noqa: BLE001
            cover_side = 0

    return {
        "path": str(target),
        "filename": target.name,
        "dir": str(target.parent),
        "ext": target.suffix.lower().lstrip("."),
        "size": target.stat().st_size,
        "title": meta.get("title") or "",
        "artist": meta.get("artist") or "",
        "album": meta.get("album") or "",
        "album_artist": meta.get("album_artist") or "",
        "year": meta.get("year") or "",
        "track_num": meta.get("track_num"),
        "duration": meta.get("duration") or 0,
        "bitrate": meta.get("bitrate") or 0,
        "has_cover": bool(meta.get("has_cover")),
        "cover_side": cover_side,
        "has_lyrics": bool(meta.get("has_lyrics")),
    }


def _guess_title(target: Path, meta: dict) -> str:
    if (meta.get("title") or "").strip():
        return meta["title"]
    stem = target.stem
    match = _LEADING_TRACK_RE.match(stem)
    if match:
        stem = stem[match.end():].strip() or stem
    return stem


def run_external(job, raw_path: str, actions: dict, settings: dict) -> dict:
    """执行库外单文件的标签 / 封面 / 歌词处理（后台任务）。"""
    target = _resolve_path(raw_path)
    meta = read_metadata(str(target))
    tag_settings = settings.get("tags", {})
    lyric_settings = settings.get("lyrics", {})
    cover_conf = settings.get("cover", {})

    track = {
        "title": _guess_title(target, meta),
        "artist": meta.get("artist") or "",
        "album": meta.get("album") or "",
        "album_artist": meta.get("album_artist") or "",
        "year": meta.get("year") or "",
        "track_num": meta.get("track_num"),
        "filename": target.name,
    }

    job.set_total(1)
    job.log(f"开始处理：{target}")

    need_scrape = bool(actions.get("tags") or actions.get("cover") or actions.get("lyrics"))
    scraped = None
    if need_scrape:
        job.log("按音源顺序匹配元数据…")
        scraped = scraper.scrape_with_priority(
            str(target),
            {"title": track["title"], "artist": track["artist"], "album": track["album"]},
            settings.get("sources"),
        )
        if scraped:
            job.log(
                f"匹配命中：{scraped.get('title') or '?'} - {scraped.get('artist') or '?'}"
                f"（{SOURCE_NAMES.get(scraped.get('_source'), scraped.get('_source') or '未知音源')}）"
            )
        else:
            job.log("没有匹配到合适的元数据，跳过刮削部分", level="warn")

    notes = []

    if actions.get("tags"):
        changes = plan_tag_changes(track, scraped, tag_settings)
        if changes:
            try:
                write_metadata(str(target), changes)
                notes.append("标签 " + "、".join(changes.keys()))
                job.log("已写入标签：" + "、".join(f"{k}={v}" for k, v in changes.items()))
            except Exception as exc:  # noqa: BLE001
                job.log(f"写入标签失败：{exc}", level="error")
        else:
            job.log("标签无需改动")

    if actions.get("cover"):
        data = None
        mime = "image/jpeg"
        source_note = ""
        if scraped:
            fetched = fetch_high_res_cover(
                scraped.get("_source") or "",
                scraped.get("_id") or "",
                int(cover_conf.get("min_side", 1000)),
            )
            if fetched:
                data = fetched["data"]
                mime = fetched.get("mime") or "image/jpeg"
                source_note = f"{fetched['width']}×{fetched['height']}（{scraped.get('_source_label') or scraped.get('_source')}）"
            elif scraped.get("_cover_data"):
                try:
                    data = base64.b64decode(scraped["_cover_data"])
                    info = inspect_image(data)
                    source_note = f"{info.get('width', '?')}×{info.get('height', '?')}（刮削接口）"
                    if info.get("format") == "png":
                        mime = "image/png"
                except Exception:  # noqa: BLE001
                    data = None

        if data:
            try:
                write_cover(str(target), data, mime)
                notes.append(f"内嵌封面 {source_note}")
                job.log(f"已写入内嵌封面：{source_note}")
                if actions.get("save_cover_file"):
                    cover_file = target.parent / "cover.jpg"
                    cover_file.write_bytes(data)
                    job.log(f"已保存同目录封面：{cover_file.name}（{len(data) // 1024} KB）")
                    notes.append("封面文件")
            except Exception as exc:  # noqa: BLE001
                job.log(f"写入封面失败：{exc}", level="error")
        else:
            job.log("没有拿到可用封面", level="warn")

    if actions.get("lyrics"):
        lyrics = (scraped or {}).get("lyrics") or ""
        if not lyrics:
            lyrics = scraper.fetch_lyrics(
                str(target),
                {"title": track["title"], "artist": track["artist"], "album": track["album"]},
                settings.get("sources"),
            ) or ""
        has_lyrics = bool(meta.get("has_lyrics"))
        should_write = lyrics and (not has_lyrics or lyric_settings.get("overwrite"))
        if should_write:
            try:
                write_lyrics(str(target), lyrics)
                notes.append("歌词")
                job.log("已写入歌词")
            except Exception as exc:  # noqa: BLE001
                job.log(f"写入歌词失败：{exc}", level="error")
        elif lyrics and has_lyrics:
            job.log("已有歌词且未开启覆盖，保持不变")
        else:
            job.log("没有获取到歌词", level="warn")

    job.bump("succeeded")
    job.bump("processed")
    summary = "、".join(notes) if notes else "没有需要改动的内容"
    job.set_message(summary)
    job.log(f"处理完成：{summary}")
    return {"message": summary}