"""
封面增强服务

现有刮削链路（metadata_scraper → netease/qq）会把封面统一缩到 500×500，
无法满足「封面分辨率」类规范。这里按音源单独取原始封面地址，并支持
指定目标边长下载，供刷洗元数据使用。
"""

import io
import logging
import re
from urllib.parse import urlsplit

import requests
from PIL import Image

logger = logging.getLogger("tunetree")

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)

# 各音源可尝试的封面边长（从大到小，命中即返回）
_NETEASE_SIZES = (2000, 1500, 1300, 1000, 800, 500, 300)
_QQ_SIZES = (1500, 800, 500, 300)
# Apple Music 官方原图常见上限为 3000×3000（「不压缩」模式下按最高画质取）
_APPLE_SIZES = (3000, 2500, 2000, 1500, 1200, 600, 300)

_session = None


def _get_session() -> requests.Session:
    global _session
    if _session is None:
        session = requests.Session()
        session.headers.update({"User-Agent": _UA})
        _session = session
    return _session


def inspect_image(data: bytes) -> dict:
    """读取图片基础信息（边长、格式、体积）。解析失败返回空字典。"""
    if not data:
        return {}
    info = {"bytes": len(data)}
    try:
        with Image.open(io.BytesIO(data)) as img:
            info["width"], info["height"] = img.size
            info["format"] = (img.format or "").lower()
    except Exception:  # noqa: BLE001
        return {}
    return info


def is_square(info: dict, tolerance: float = 0.1) -> bool:
    w, h = info.get("width") or 0, info.get("height") or 0
    if not w or not h:
        return False
    ratio = w / h
    return (1 - tolerance) <= ratio <= (1 + tolerance)


def optimize_cover(data: bytes, max_side: int = 1500,
                   quality: int = 92) -> tuple[bytes, str]:
    """把封面压缩到 max_side 以内并转为 JPEG，用于「减小体积占用」。"""
    with Image.open(io.BytesIO(data)) as img:
        if img.mode in ("RGBA", "LA", "P"):
            background = Image.new("RGB", img.size, (255, 255, 255))
            converted = img.convert("RGBA")
            background.paste(converted, mask=converted.split()[-1])
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")

        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.LANCZOS)

        buffer = io.BytesIO()
        img.save(buffer, format="JPEG", quality=quality, optimize=True)
        return buffer.getvalue(), "image/jpeg"


def _download(url: str, timeout: int = 12) -> bytes | None:
    try:
        resp = _get_session().get(url, timeout=timeout)
        if resp.status_code != 200 or len(resp.content) < 2000:
            return None
        return resp.content
    except Exception as exc:  # noqa: BLE001
        logger.debug("封面下载失败 %s: %s", url, exc)
        return None


def _netease_cover_url(song_id: str, size: int) -> str | None:
    url = "https://music.163.com/api/song/detail/"
    try:
        payload = _get_session().post(
            url,
            params={"id": song_id, "ids": f"[{song_id}]"},
            headers={"Referer": "https://music.163.com/"},
            timeout=10,
        ).json()
        songs = payload.get("songs") or []
        if not songs:
            return None
        pic_url = (songs[0].get("album") or {}).get("picUrl") or ""
        if not pic_url:
            return None
        base = pic_url.split("?")[0]
        return f"{base}?param={size}y{size}"
    except Exception as exc:  # noqa: BLE001
        logger.debug("获取网易云封面地址失败 song_id=%s: %s", song_id, exc)
        return None


def _qq_cover_url(song_mid: str, size: int) -> str | None:
    try:
        from services.qqmusic_api import QQMusicApi

        data = QQMusicApi._request(
            "get_song_detail_yqq", "music.pf_song_detail_svr", {"song_mid": song_mid}
        )
        album = ((data or {}).get("track_info") or {}).get("album") or {}
        album_mid = album.get("mid") or album.get("pmid")
        if not album_mid:
            return None
        return f"https://y.gtimg.cn/music/photo_new/T002R{size}x{size}M000{album_mid}.jpg"
    except Exception as exc:  # noqa: BLE001
        logger.debug("获取 QQ 音乐封面地址失败 mid=%s: %s", song_mid, exc)
        return None


def _apple_cover_url(source_id: str, size: int) -> str | None:
    """Apple Music 封面地址：直接把占位尺寸替换为目标边长。"""
    try:
        from services.apple_music_api import AppleMusicApi

        if source_id.startswith("http"):
            return AppleMusicApi.artwork_url(source_id, size)
        # 兜底：传入的是合集 ID 时先查一次封面地址
        payload = _get_session().get(
            "https://itunes.apple.com/lookup",
            params={"id": source_id, "entity": "song", "country": "cn"},
            timeout=10,
        ).json()
        rows = payload.get("results") or []
        artwork = next(
            (r.get("artworkUrl100") for r in rows if r.get("artworkUrl100")), None
        )
        if not artwork:
            return None
        return AppleMusicApi.artwork_url(artwork, size)
    except Exception as exc:  # noqa: BLE001
        logger.debug("获取 Apple Music 封面地址失败 id=%s: %s", source_id, exc)
        return None


def _size_plan(sizes, preferred: int) -> list[int]:
    """按「首选边长」生成取图尺寸顺序：首选分辨率优先，没有则向下顺延。

    - 首选值本身可用时排第一；
    - 其次尝试略高于首选的档位（音源通常只能按固定档位出图）；
    - 再向下逐档顺延，保证不会因为首选档位缺失而拿不到封面；
    - preferred 为 0 表示「最高」，直接按从大到小取音源可拉取的最高分辨率。
    """
    ordered = sorted({int(s) for s in sizes if s})
    preferred = int(preferred or 0)
    if not ordered:
        return []
    if preferred <= 0:
        return list(reversed(ordered))
    above = [s for s in ordered if s >= preferred]
    below = [s for s in reversed(ordered) if s < preferred]
    return above + below


def fetch_high_res_cover(source: str, source_id: str,
                         min_side: int = 1000) -> dict | None:
    """按音源抓取封面，优先首选边长（min_side），无该档位时向下顺延。

    返回 {data, mime, width, height, source, url}；失败返回 None。
    """
    if not source_id:
        return None
    source_id = str(source_id)

    if source == "cloud":
        candidates = _size_plan(_NETEASE_SIZES, min_side)
        for size in candidates:
            url = _netease_cover_url(source_id, size)
            if not url:
                break
            data = _download(url)
            info = inspect_image(data or b"")
            if info.get("width"):
                return {
                    "data": data,
                    "mime": "image/jpeg",
                    "width": info["width"],
                    "height": info["height"],
                    "source": "cloud",
                    "url": url,
                }
        return None

    if source == "qq":
        candidates = _size_plan(_QQ_SIZES, min_side)
        for size in candidates:
            url = _qq_cover_url(source_id, size)
            if not url:
                break
            data = _download(url)
            info = inspect_image(data or b"")
            # QQ 在请求尺寸不可用时会返回更小图，这里按实际边长判断
            if info.get("width") and info["width"] >= min(size * 0.5, 300):
                return {
                    "data": data,
                    "mime": "image/jpeg",
                    "width": info["width"],
                    "height": info["height"],
                    "source": "qq",
                    "url": url,
                }
        return None

    if source == "kugou":
        # 酷狗没有尺寸参数接口，原图 = album_img 去掉 /{size}/ 段
        from services.kugou_api import KugouApi

        data = KugouApi.fetch_cover_original(source_id)
        info = inspect_image(data or b"")
        if info.get("width"):
            return {
                "data": data,
                "mime": "image/png" if info.get("format") == "png" else "image/jpeg",
                "width": info["width"],
                "height": info["height"],
                "source": "kugou",
                "url": "",
            }
        return None

    if source == "apple":
        candidates = _size_plan(_APPLE_SIZES, min_side)
        for size in candidates:
            url = _apple_cover_url(source_id, size)
            if not url:
                break
            data = _download(url)
            info = inspect_image(data or b"")
            if info.get("width") and info["width"] >= min(size * 0.5, 300):
                return {
                    "data": data,
                    "mime": "image/png" if info.get("format") == "png" else "image/jpeg",
                    "width": info["width"],
                    "height": info["height"],
                    "source": "apple",
                    "url": url,
                }
        return None

    return None


def safe_cover_url(url: str) -> str:
    """仅用于日志展示：去掉查询参数里的敏感信息。"""
    try:
        parts = urlsplit(url)
        return re.sub(r"[?&](auth|token)=[^&]+", "", parts.path)
    except Exception:  # noqa: BLE001
        return ""