"""
Apple Music 数据源

通过 Apple 公开的 iTunes Search / Lookup 接口获取歌曲元数据与高清封面。
说明：
- 搜索接口单次即可返回歌名、艺术家、专辑、发行年份、音轨号与封面地址，
  因此刮削时不需要再逐首请求详情，能显著减少外呼次数；
- 封面地址形如 ``.../100x100bb.jpg``，把尺寸段替换为 ``3000x3000bb.jpg``
  即可拿到官方提供的最高画质原图（实际可用尺寸以服务端返回为准）；
- 官方接口不提供歌词，歌词由后续音源（QQ 音乐 / 网易云 / 酷狗）补齐。
"""

import io
import logging
import re
import threading
import time
from typing import Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger("tunetree")

_LOCAL = threading.local()

_SEARCH_URL = "https://itunes.apple.com/search"
_LOOKUP_URL = "https://itunes.apple.com/lookup"

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)

# 搜索结果里的封面占位尺寸，例如 100x100bb.jpg / 60x60bb.png
_ARTWORK_SIZE_RE = re.compile(r"/\d+x\d+bb\.(jpg|jpeg|png)", re.IGNORECASE)

# 官方搜索接口限流约 20 次/分钟：这里做最小间隔 + 命中 429 后冷却，
# 冷却期间直接放弃 Apple，交由后续音源处理，避免整库任务卡住。
_MIN_INTERVAL = 2.5
_COOLDOWN_SECONDS = 60
_rate_lock = threading.Lock()
_last_call_at = 0.0
_cooldown_until = 0.0

# 同一关键词在反复刮削/预览时复用结果，减少外呼
_CACHE_TTL = 3 * 3600
_cache: dict[tuple, tuple] = {}


def _wait_turn() -> None:
    global _last_call_at
    with _rate_lock:
        now = time.time()
        if now < _cooldown_until:
            raise RuntimeError("Apple Music 接口冷却中")
        wait = _last_call_at + _MIN_INTERVAL - now
        if wait > 0:
            time.sleep(min(wait, _MIN_INTERVAL))
        _last_call_at = time.time()


def _mark_rate_limited() -> None:
    global _cooldown_until
    with _rate_lock:
        _cooldown_until = time.time() + _COOLDOWN_SECONDS

# 台湾/香港区返回繁体元数据，统一转为简体，避免与本地标签产生重名
_OPENCC = None
_OPENCC_TRIED = False


def to_simplified(text: str) -> str:
    global _OPENCC, _OPENCC_TRIED
    if not text:
        return text
    if not _OPENCC_TRIED:
        _OPENCC_TRIED = True
        try:
            import opencc

            _OPENCC = opencc.OpenCC("t2s")
        except Exception:  # noqa: BLE001
            _OPENCC = None
    if _OPENCC is None:
        return text
    try:
        return _OPENCC.convert(text)
    except Exception:  # noqa: BLE001
        return text


def _get_session() -> requests.Session:
    session = getattr(_LOCAL, "session", None)
    if session is None:
        retry = Retry(
            total=1,
            connect=1,
            read=1,
            backoff_factor=0.3,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=["GET"],
        )
        session = requests.Session()
        session.headers.update({"User-Agent": _UA, "Accept": "application/json"})
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=16, max_retries=retry)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        _LOCAL.session = session
    return session


def _format_duration(millis) -> str:
    total = int((millis or 0) / 1000)
    return f"{total // 60}:{total % 60 // 10}{total % 60}"


class AppleMusicApi:
    """Apple Music（iTunes）接口封装，返回结构与其它音源保持一致。"""

    @classmethod
    def _search(cls, term: str, country: str = "tw",
                limit: int = 12) -> List[Dict]:
        params = {
            "term": term,
            "media": "music",
            "entity": "song",
            "limit": limit,
            "country": country,
        }
        _wait_turn()
        resp = _get_session().get(_SEARCH_URL, params=params, timeout=10)
        if resp.status_code == 429:
            _mark_rate_limited()
        resp.raise_for_status()
        return resp.json().get("results") or []

    @classmethod
    def search_song(cls, keyword: str, limit: int = 12) -> List[Dict]:
        """搜索歌曲，返回统一结构的候选列表（不做二次详情请求）。"""
        # 关键词由「歌名|艺术家|专辑」拼成，iTunes 用空格分词更准，专辑词反而降低召回
        parts = [p.strip() for p in re.split(r"\|", keyword or "") if p.strip()]
        term = " ".join(parts[:2]) if parts else keyword
        term = re.sub(r"[|!@#$%^&*/]+", " ", term).strip()
        if not term:
            return []

        cache_key = (term, limit)
        cached = _cache.get(cache_key)
        if cached and cached[0] > time.time():
            return cached[1]

        items: List[Dict] = []
        # 中国区商店的搜索索引不返回中文结果，依次在台湾、香港、美国区检索
        for country in ("tw", "hk", "us", "cn"):
            try:
                items = cls._search(term, country=country, limit=limit)
            except RuntimeError as exc:
                # 处于限流冷却期，直接放弃本次 Apple 匹配
                logger.info("Apple Music 暂不可用：%s", exc)
                return []
            except Exception as exc:  # noqa: BLE001
                logger.warning("Apple Music 搜索失败（%s）: %s", country, exc)
                items = []
            if items:
                break
        if not items:
            return []

        results = []
        for item in items:
            if item.get("wrapperType") not in (None, "track") and item.get("kind") != "song":
                continue
            if not item.get("trackName"):
                continue
            artwork = item.get("artworkUrl100") or item.get("artworkUrl60") or ""
            collection_id = item.get("collectionId")
            results.append(
                {
                    # 以封面地址作为稳定标识：高清封面可直接由它推导，无需再查详情
                    "idOrMd5": artwork or f"collection:{collection_id}",
                    "songName": to_simplified(item.get("trackName", "")),
                    "singer": to_simplified(item.get("artistName", "")),
                    "album": to_simplified(item.get("collectionName", "")),
                    "duration": _format_duration(item.get("trackTimeMillis")),
                    "_artwork": artwork,
                    "_collection_id": collection_id,
                    "_track_number": item.get("trackNumber"),
                    "_track_count": item.get("trackCount"),
                    "_year": (item.get("releaseDate") or "")[:4],
                    "_country": item.get("country") or "",
                    "_preview": item.get("previewUrl") or "",
                }
            )
        logger.info("Apple Music 返回 %s 条候选", len(results))
        if len(_cache) > 500:
            _cache.clear()
        _cache[cache_key] = (time.time() + _CACHE_TTL, results)
        return results

    @classmethod
    def get_song_info(cls, song_id: str) -> Optional[Dict]:
        """按封面地址或合集 ID 反查歌曲详情（兼容旧流程，一般无需调用）。"""
        try:
            if str(song_id).startswith("http"):
                # 封面地址能直接推导高清图，无需查询
                return None
            params = {"id": song_id, "entity": "song", "country": "cn"}
            data = _get_session().get(_LOOKUP_URL, params=params, timeout=10).json()
            rows = data.get("results") or []
            track = next((r for r in rows if r.get("wrapperType") == "track"), None)
            if not track:
                return None
            return {
                "singer": to_simplified(track.get("artistName", "")),
                "songName": to_simplified(track.get("trackName", "")),
                "album": to_simplified(track.get("collectionName", "")),
                "year": (track.get("releaseDate") or "")[:4],
                "trackNumber": (track.get("trackNumber"), track.get("trackCount")),
                "duration": _format_duration(track.get("trackTimeMillis")),
                "picBuffer": io.BytesIO(),
                "lyric": "",
                "_artwork": track.get("artworkUrl100") or "",
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Apple Music 获取详情失败: %s", exc)
            return None

    @classmethod
    def artwork_url(cls, artwork: str, size: int) -> Optional[str]:
        """把封面地址改写为指定边长的高清版本。"""
        if not artwork:
            return None
        return _ARTWORK_SIZE_RE.sub(f"/{int(size)}x{int(size)}bb.\\1", artwork)