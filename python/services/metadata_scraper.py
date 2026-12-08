"""
元数据刮削服务模块
统一管理不同数据源的 API 调用
"""

import re
import time
import logging
import base64
import unicodedata
from typing import List, Dict, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
from services.netease_api import NeteaseApi
from services.qqmusic_api import QQMusicApi
from services.kugou_api import KugouApi
from services.apple_music_api import AppleMusicApi
import config

logger = logging.getLogger("tunetree")

# 全局共享的线程池：刮削需要的歌曲详情可以并发抓取，
# 复用线程避免每次搜索都重新创建/销毁线程带来的开销。
_SHARED_EXECUTOR = ThreadPoolExecutor(
    max_workers=12, thread_name_prefix="scraper"
)


def normalize_str(text: str) -> str:
    """对字符串进行Unicode正规化，用于比较"""
    if not text:
        return ""
    return unicodedata.normalize("NFKC", text).lower().strip()


# 文件名 "A - B.ext" 里的横杠可能是 ASCII hyphen、en dash、em dash 或全角 hyphen。
_DASH_CHARS = "-\u2013\u2014\uff0d"  # - – — －
_DASH_INNER = re.escape(_DASH_CHARS)
# 按第一个横杠切分：左段不含横杠，右段可含（歌名/歌手本身可能带横杠）
_FILENAME_PAIR_RE = re.compile(
    "^\\s*([^" + _DASH_INNER + "]+?)\\s*[" + _DASH_INNER + "]\\s*(.+?)\\s*$"
)
# 剥离开头的音轨号前缀，避免 "01 - 歌手 - 歌名" 把 "01" 当成歌手
_TRACK_PREFIX_RE = re.compile(r"^\s*\d{1,3}\s*[.\-_\u2013\u2014\uff0d ]\s*")


_KNOWN_ARTIST_CACHE: dict = {"at": 0.0, "keys": set()}


def _known_artist_keys() -> set:
    """曲库里已存在的艺术家名（归一化）。用于判断 "A - B" 哪边是歌手。

    文件名本身有歧义时，库里已有的艺术家名是最可靠的锚点：
    "胡思乱想-王菲" 里王菲是已知艺术家，就能按「歌名-歌手」解析。
    """
    now = time.time()
    if now - _KNOWN_ARTIST_CACHE["at"] < 60 and _KNOWN_ARTIST_CACHE["keys"]:
        return _KNOWN_ARTIST_CACHE["keys"]
    keys = set()
    try:
        from models.db import get_db

        rows = get_db().execute("SELECT name FROM artists").fetchall()
        keys = {_name_key(row["name"]) for row in rows if row["name"]}
    except Exception as exc:  # noqa: BLE001
        logger.debug("读取艺术家列表失败，文件名顺序回退目录锚点: %s", exc)
    _KNOWN_ARTIST_CACHE.update({"at": now, "keys": keys})
    return keys


def _name_key(text: str) -> str:
    """归一化名称用于目录锚点匹配：NFKC、小写、去除空白与常见标点。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    return re.sub(r"[\s.,·、_\-\u2013\u2014\uff0d'\"()（）\[\]【】]+", "", s)


class RateLimitException(Exception):
    """API 风控异常"""

    pass


class MetadataScraper:
    """
    元数据刮削器，整合多个数据源
    """

    TITLE_WEIGHT = 10
    ARTIST_WEIGHT = 8
    ALBUM_WEIGHT = 6
    TRACK_WEIGHT = 5
    YEAR_WEIGHT = 4

    def __init__(self):
        self.api_order = ["apple", "qq", "cloud", "kugou"]
        self._kugou_rate_limited = False

    def _calculate_match_score(self, result: Dict, keywords: Dict) -> float:
        """
        计算搜索结果与关键词的匹配分数

        keywords 由 _build_search_keywords 构建，所有参考值已解析完毕，
        本方法只需按字段取值评分，无需再解析 current_meta / user_input。

        加分规则：
        - 歌名精确匹配：+10分 / 部分匹配：+5分
        - 艺术家精确匹配：+8分 / 部分匹配：+4分
        - 专辑精确匹配：+6分 / 部分匹配：+3分
        - 音轨号匹配：+5分
        - 年份匹配：+4分

        扣分规则：
        - 歌名不匹配：-8分
        - 艺术家不匹配：-6.4分
        - 专辑不匹配：-4.8分
        - 音轨号不匹配：-4分
        - 年份不匹配：-3分
        - 在排除列表中：-1000分（确保沉底）
        """
        score = 0.0
        # 百分比只看标题/艺术家/专辑这类身份字段；音轨号、年份仍参与排序，
        # 但文件名里的序号常与音源不一致，混进百分比会让精确匹配显示成 69%。
        text_score = 0.0
        text_max = 0.0

        # 排除列表：在排除列表中的结果扣大分，排序后自然沉底
        exclude_ids = keywords.get("exclude_ids", [])
        if exclude_ids and result.get("_id") in exclude_ids:
            score -= 1000

        # 文本类字段评分：精确 / 部分匹配 / 不匹配
        text_fields = [
            ("title", self.TITLE_WEIGHT),
            ("artist", self.ARTIST_WEIGHT),
            ("album", self.ALBUM_WEIGHT),
        ]
        for field, weight in text_fields:
            kw_val = keywords.get(field, "")
            if not kw_val:
                continue
            text_max += weight
            kw_norm = normalize_str(kw_val)
            res_norm = normalize_str(result.get(field, ""))
            if res_norm == kw_norm:
                score += weight
                text_score += weight
            elif kw_norm in res_norm or res_norm in kw_norm:
                score += weight * 0.5
                text_score += weight * 0.5
            elif res_norm:
                score -= weight * 0.8
                text_score -= weight * 0.8

        # 音轨号评分
        ref_track = keywords.get("track_num")
        if ref_track is not None:
            result_track = self._parse_track_number(result.get("track_num"))
            if result_track is not None:
                if result_track == ref_track:
                    score += self.TRACK_WEIGHT
                else:
                    score -= self.TRACK_WEIGHT * 0.8

        # 年份评分
        ref_year = keywords.get("year")
        if ref_year is not None:
            result_year = self._parse_year(result.get("year"))
            if result_year is not None:
                if result_year == ref_year:
                    score += self.YEAR_WEIGHT
                else:
                    score -= self.YEAR_WEIGHT * 0.75

        result["_match_score"] = score
        result["_match_score_max"] = text_max
        result["_match_percent"] = (
            round(max(0.0, min(1.0, text_score / text_max)) * 100) if text_max else 0
        )
        return score

    def _parse_year(self, year_value) -> int:
        """
        解析年份，返回整数或None
        """
        if year_value is None:
            return None
        if isinstance(year_value, int):
            return year_value if 1000 <= year_value <= 9999 else None
        if isinstance(year_value, str):
            match = re.search(r"(\d{4})", year_value.strip())
            if match:
                return int(match.group(1))
        return None

    def _parse_track_number(self, track_value) -> int:
        """
        解析音轨号，处理各种格式
        返回整数或None
        """
        if track_value is None:
            return None

        # 处理字符串形式的音轨号，如 "04", "4/12", "4"
        if isinstance(track_value, str):
            # 提取开头的数字部分
            match = re.match(r"^\s*(\d+)\s*[/\-]?.*$", track_value.strip())
            if match:
                return int(match.group(1))
            return None

        # 处理整数或整数形式的字符串
        try:
            return int(track_value)
        except (ValueError, TypeError):
            return None

    def _extract_track_from_filename(self, filename: str) -> int:
        """
        从文件名提取音轨号
        支持格式："04. 21 Grams.mp3", "04 - Song.mp3", "04_Song.mp3" 等
        """
        if not filename:
            return None

        # 获取不带扩展名的文件名
        import os

        filename_no_ext = os.path.splitext(os.path.basename(filename))[0]

        # 匹配开头的音轨号格式："04." 或 "04 -" 或 "04_" 或 "04 "
        match = re.match(r"^\s*(\d{1,3})\s*[.\-_ ]+.*$", filename_no_ext)
        if match:
            return int(match.group(1))

        return None

    @staticmethod
    def _decide_filename_order(
        left: str, right: str, dir_artist: Optional[str],
        known_artists: Optional[set] = None,
    ) -> str:
        """判断 "A - B" 中哪一段是歌手。

        - 显式配置 artist-title / title-artist 直接生效；
        - auto：把目录里的歌手名当锚点，精确命中优先，其次子串命中；
        - 再做一次曲库已知艺术家锚点，"晴天-王菲" 这种反序也能认出王菲；
        - 两边都命中或都不命中时回退 artist-title（保持历史行为，
          避免误伤既有曲库）。
        """
        configured = (
            getattr(config, "TRACK_FILENAME_ORDER", "auto") or "auto"
        ).strip().lower()
        if configured in ("artist-title", "title-artist"):
            return configured

        anchor = _name_key(dir_artist)
        if anchor:
            lk, rk = _name_key(left), _name_key(right)
            if lk == anchor and rk != anchor:
                return "artist-title"
            if rk == anchor and lk != anchor:
                return "title-artist"
            # 目录歌手名只是文件片段的一部分，如 "晴天-周杰伦Live"
            if lk and anchor in lk and not (rk and anchor in rk):
                return "artist-title"
            if rk and anchor in rk and not (lk and anchor in lk):
                return "title-artist"

        known = known_artists if known_artists is not None else _known_artist_keys()
        if known:
            lk, rk = _name_key(left), _name_key(right)
            left_known = bool(lk) and lk in known
            right_known = bool(rk) and rk in known
            if right_known and not left_known:
                return "title-artist"
            if left_known and not right_known:
                return "artist-title"

        return "artist-title"

    def guess_filename_fields(self, filename: str) -> Dict:
        """只按文件名猜歌名/艺术家，供手动刮削面板在标签为空时预填。

        与自动刮削共用同一套顺序判断，避免面板猜的和实际搜的不一致。
        """
        import os

        stem = os.path.splitext(os.path.basename(filename or ""))[0]
        stem = _TRACK_PREFIX_RE.sub("", stem).strip()
        match = _FILENAME_PAIR_RE.match(stem)
        if not match:
            return {"title": "", "artist": "", "order": ""}
        left, right = match.group(1).strip(), match.group(2).strip()
        if not left or not right:
            return {"title": "", "artist": "", "order": ""}
        parts = [p for p in os.path.dirname(filename or "").replace("\\", "/").split("/")
                 if p and p.strip()]
        dir_artist = parts[-2] if len(parts) >= 2 else (parts[-1] if parts else None)
        order = self._decide_filename_order(left, right, dir_artist)
        if order == "title-artist":
            return {"title": left, "artist": right, "order": order}
        return {"title": right, "artist": left, "order": order}

    def _build_search_keywords(
        self,
        filename: str,
        current_meta: Dict,
        user_input: Dict = None,
        exclude_ids: List[str] = None,
    ) -> Dict:
        """
        构建搜索关键词字典

        返回格式：
        {
            "title": "歌名",
            "artist": "艺术家",
            "album": "专辑",
            "track_num": 1,        # 已解析为int或None
            "year": 2026,          # 已解析为int或None
            "keyword": "歌名|艺术家|专辑"  (直接用于搜索接口的关键词字符串)
            "exclude_ids": ["aa", "bb"]
        }
        各文本字段可能为空字符串。

        优先级：
        1. 用户输入（user_input）- 最高优先级
        2. 元数据标签（current_meta）
        3. 文件名解析
        4. 目录路径解析
        """
        user_input = user_input or {}

        import os

        filename_no_ext = os.path.splitext(os.path.basename(filename))[0]

        # 检查用户输入
        has_user_title = user_input.get("title") and user_input["title"].strip()
        has_user_artist = user_input.get("artist") and user_input["artist"].strip()
        has_user_album = user_input.get("album") and user_input["album"].strip()

        # 检查元数据
        has_meta_title = current_meta.get("title") and current_meta["title"].strip()
        has_meta_artist = current_meta.get("artist") and current_meta["artist"].strip()
        has_meta_album = current_meta.get("album") and current_meta["album"].strip()

        # 目录里的歌手名作为顺序判断的锚点（不改变下面已有的路径兜底逻辑）。
        dir_artist_hint = None
        try:
            _parts = [
                p for p in os.path.dirname(filename).replace("\\", "/").split("/")
                if p and p.strip()
            ]
            if len(_parts) >= 2:
                dir_artist_hint = _parts[-2]
            elif len(_parts) == 1:
                dir_artist_hint = _parts[0]
        except Exception:
            pass

        # 从文件名解析 artist/title（仅当用户输入和元数据都没有这两个字段时）。
        # 同时支持 "歌手 - 歌名" 与 "歌名 - 歌手"，顺序由目录锚点/配置决定。
        parsed_artist = None
        parsed_title = None
        # 标签只有歌名或只有歌手时也要能补另一半：用已有的那一半判断文件名顺序
        need_parse = (
            not has_user_title
            and not has_user_artist
            and not (has_meta_title and has_meta_artist)
        )
        if need_parse:
            stem = _TRACK_PREFIX_RE.sub("", filename_no_ext).strip()
            match = _FILENAME_PAIR_RE.match(stem)
            if match:
                left, right = match.group(1).strip(), match.group(2).strip()
                if left and right:
                    order = self._decide_filename_order(left, right, dir_artist_hint)
                    if order == "title-artist":
                        parsed_title, parsed_artist = left, right
                    else:
                        parsed_artist, parsed_title = left, right
                    # 已有一侧标签时，用它校正左右顺序，比目录锚点更可靠
                    if has_meta_title and not has_meta_artist:
                        known_title = self._title_key(current_meta["title"])
                        if known_title and known_title == self._title_key(left):
                            parsed_title, parsed_artist = left, right
                        elif known_title and known_title == self._title_key(right):
                            parsed_title, parsed_artist = right, left
                    elif has_meta_artist and not has_meta_title:
                        known_artist = _name_key(current_meta["artist"])
                        if known_artist and known_artist == _name_key(left):
                            parsed_artist, parsed_title = left, right
                        elif known_artist and known_artist == _name_key(right):
                            parsed_artist, parsed_title = right, left
                    logger.info(
                        "从文件名解析(%s): artist=%r, title=%r, 目录锚点=%r",
                        order, parsed_artist, parsed_title, dir_artist_hint,
                    )

        # 确定歌名：优先用户输入，其次元数据，然后解析结果，最后文件名
        title = ""
        if has_user_title:
            title = user_input["title"]
        elif has_meta_title:
            title = current_meta["title"]
        elif parsed_title:
            title = parsed_title
        else:
            cleaned_title = re.sub(r"^\d+\s*[.-]\s*", "", filename_no_ext)
            title = cleaned_title if cleaned_title else filename_no_ext

        # 确定艺术家：优先用户输入，其次元数据，然后解析结果，最后从目录路径提取
        artist_from_path = None
        album_from_path = None

        if (
            not has_user_artist
            and not has_user_album
            and not has_meta_artist
            and not has_meta_album
            and not parsed_artist
        ):
            try:
                relative_path = os.path.dirname(filename)
                path_parts = relative_path.replace("\\", "/").strip("/").split("/")
                path_parts = [p for p in path_parts if p and p.strip()]

                if len(path_parts) >= 2:
                    artist_from_path = path_parts[-2]
                    album_from_path = path_parts[-1]
                    logger.info(
                        f"从目录路径解析: artist='{artist_from_path}', album='{album_from_path}'"
                    )
                elif len(path_parts) == 1:
                    artist_from_path = path_parts[0]
                    logger.info(f"从目录路径解析: artist='{artist_from_path}'")
            except Exception as e:
                logger.debug(f"从路径解析艺术家失败: {e}")

        artist = ""
        if has_user_artist:
            artist = user_input["artist"]
        elif has_meta_artist:
            artist = current_meta["artist"]
        elif parsed_artist:
            artist = parsed_artist
        elif artist_from_path:
            artist = artist_from_path

        # 确定专辑：优先用户输入，其次元数据，然后路径提取
        album = ""
        if has_user_album:
            album = user_input["album"]
        elif has_meta_album:
            album = current_meta["album"]
        elif album_from_path:
            album = album_from_path

        # 确定音轨号：优先级 user_input > meta > 文件名提取
        track_num = None
        if user_input.get("track_num"):
            track_num = self._parse_track_number(user_input["track_num"])
        if track_num is None and current_meta.get("track_num"):
            track_num = self._parse_track_number(current_meta["track_num"])
        if track_num is None:
            track_num = self._extract_track_from_filename(filename)

        # 确定年份：优先级 user_input > meta
        year = None
        if user_input.get("year"):
            year = self._parse_year(user_input["year"])
        if year is None and current_meta.get("year"):
            year = self._parse_year(current_meta["year"])

        # 构建搜索关键词字符串：歌名|艺术家|专辑（跳过空值）
        keyword_parts = [p for p in [title, artist, album] if p]
        keyword = "|".join(keyword_parts)

        return {
            "title": title,
            "artist": artist,
            "album": album,
            "track_num": track_num,
            "year": year,
            "keyword": keyword,
            "exclude_ids": exclude_ids or [],
            # 歌名与艺术家都来自文件名解析；匹配度低时可尝试反序重搜
            "_from_filename": bool(
                parsed_title and parsed_artist
                and not has_meta_title and not has_meta_artist
                and not has_user_title and not has_user_artist
            ),
        }

    def scrape(
        self, filename: str, current_meta: Dict, preferred_api: Optional[str] = None
    ) -> Optional[Dict]:
        """
        刮削元数据
        """
        self._kugou_rate_limited = False
        keywords = self._build_search_keywords(filename, current_meta)
        logger.info(f"开始刮削元数据，关键词: {keywords.get('keyword', '')}")

        api_list = (
            [preferred_api]
            if preferred_api and preferred_api in self.api_order
            else self.api_order
        )

        for api_name in api_list:
            logger.info(f"尝试使用 {api_name} API")
            try:
                result = self._scrape_by_api(api_name, keywords)
                if result:
                    logger.info(f"通过 {api_name} API 成功获取元数据")
                    return result
            except RateLimitException as e:
                logger.warning(f"{api_name} API 触发风控，停止刮削: {e}")
                return None
            except Exception as e:
                logger.warning(f"{api_name} API 调用失败: {e}")
                continue

        logger.warning("所有API均未找到匹配的元数据")
        return None

    def scrape_with_priority(
        self,
        filename: str,
        current_meta: Dict,
        api_order: Optional[List[str]] = None,
        retry_below: int = 50,
    ) -> Optional[Dict]:
        """按用户配置的音源优先顺序刮削（刮削中心使用）。

        与 ``scrape`` 的区别：``scrape`` 接收单个 preferred_api，命中即止；
        这里按完整顺序逐个尝试，便于用户在设置里调整「网易云 > QQ > 酷狗」。
        """
        self._kugou_rate_limited = False
        keywords = self._build_search_keywords(filename, current_meta)
        order = [api for api in (api_order or self.api_order) if api in self.api_order]
        best = None
        for api_name in order or self.api_order:
            try:
                result = self._scrape_by_api(api_name, keywords)
                if result:
                    best = result
                    break
            except RateLimitException as exc:
                logger.warning("%s API 触发风控，跳过: %s", api_name, exc)
                continue
            except Exception as exc:  # noqa: BLE001
                logger.warning("%s API 调用失败: %s", api_name, exc)
                continue

        # 文件名只有 "A - B" 时顺序可能猜反（如「胡思乱想-王菲」）：
        # 命中结果与关键词明显对不上时，换另一侧当歌手再搜一遍，取匹配度更高的。
        swapped = self._swapped_keywords(keywords)
        if swapped and (best is None or (best.get("_match_percent") or 0) < retry_below):
            logger.info(
                "文件名顺序可能猜反，按 %s / %s 反序重搜一次",
                swapped["title"], swapped["artist"],
            )
            for api_name in order or self.api_order:
                try:
                    retry = self._scrape_by_api(api_name, swapped)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("%s API 反序重搜失败: %s", api_name, exc)
                    continue
                if retry and (
                    best is None
                    or (retry.get("_match_percent") or 0) > (best.get("_match_percent") or 0)
                ):
                    best = retry
                break
        return best

    @staticmethod
    def _swapped_keywords(keywords: Dict) -> Optional[Dict]:
        if not keywords.get("_from_filename"):
            return None
        title = (keywords.get("title") or "").strip()
        artist = (keywords.get("artist") or "").strip()
        if not title or not artist:
            return None
        swapped = dict(keywords)
        swapped["title"], swapped["artist"] = artist, title
        swapped["keyword"] = "|".join(
            p for p in [swapped["title"], swapped["artist"], swapped.get("album")] if p
        )
        return swapped

    # Apple Music 需要较高的匹配置信度才采纳，否则顺延到 QQ / 网易云 / 酷狗
    APPLE_MIN_CONFIDENCE = 12.0

    @staticmethod
    def _title_key(text: str) -> str:
        """去掉括号内的版本说明后用于严格比对的歌名。"""
        text = re.sub(r"[\(（\[【].*?[\)）\]】]", "", normalize_str(text or ""))
        text = re.sub(r"\s+", " ", text).strip()
        return text

    def _apple_item_to_dict(self, item: Dict) -> Dict:
        song_info = {
            "songName": item.get("songName", ""),
            "singer": item.get("singer", ""),
            "album": item.get("album", ""),
            "year": item.get("_year", ""),
            "trackNumber": (
                item.get("_track_number"),
                item.get("_track_count"),
            )
            if item.get("_track_number")
            else None,
            "picBuffer": None,
            "lyric": "",
        }
        result = self._song_info_to_dict(song_info, "apple")
        result["_id"] = item.get("idOrMd5") or ""
        result["_artwork"] = item.get("_artwork") or ""
        if item.get("_artwork"):
            # Apple 搜索只给封面地址，不带字节流；缩略图直接用 300px 地址，
            # 真正写入时由 cover_service 按原图档位重新下载。
            from services.apple_music_api import AppleMusicApi

            result["_has_cover"] = True
            result["_cover_url"] = AppleMusicApi.artwork_url(item["_artwork"], 300) or ""
            result["_cover_max_side"] = 3000
        return result

    def _apple_is_confident(self, result: Dict, keywords: Dict) -> bool:
        if (result.get("_match_score") or 0) < self.APPLE_MIN_CONFIDENCE:
            return False
        kw_title = self._title_key(keywords.get("title", ""))
        res_title = self._title_key(result.get("title", ""))
        if kw_title and res_title != kw_title:
            return False
        kw_artist = normalize_str(keywords.get("artist", ""))
        if kw_artist in ("未知艺术家", "未知", "unknown", "various artists", "群星"):
            kw_artist = ""
        if kw_artist:
            res_artist = normalize_str(result.get("artist", ""))
            if not res_artist or (
                kw_artist not in res_artist and res_artist not in kw_artist
            ):
                return False
        return True

    def _scrape_apple(self, keywords: Dict) -> Optional[Dict]:
        """Apple Music 刮削：取匹配度最高的一条，置信度不足则放弃。"""
        keyword = keywords.get("keyword", "")
        candidates = AppleMusicApi.search_song(keyword)
        best = None
        for item in candidates[:10]:
            result = self._apple_item_to_dict(item)
            score = self._calculate_match_score(result, keywords)
            if best is None or score > best[0]:
                best = (score, result)
        if best and self._apple_is_confident(best[1], keywords):
            logger.info(
                "Apple Music 命中（置信度 %.1f）：%s - %s",
                best[0],
                best[1].get("artist"),
                best[1].get("title"),
            )
            return best[1]
        if candidates:
            logger.info("Apple Music 无高置信度匹配，顺延下一音源")
        return None

    def fetch_lyrics(
        self,
        filename: str,
        current_meta: Dict,
        api_order: Optional[List[str]] = None,
    ) -> Optional[str]:
        """只取歌词：Apple Music 不提供歌词，按剩余音源顺序补齐。

        仅在首选音源命中但缺歌词时调用，避免整首歌重复刮削。
        """
        keywords = self._build_search_keywords(filename, current_meta)
        keyword = keywords.get("keyword", "")
        if not keyword:
            return None
        order = [
            api
            for api in (api_order or self.api_order)
            if api in ("qq", "cloud", "kugou")
        ]
        for api_name in order:
            try:
                if api_name == "cloud":
                    search_results = NeteaseApi.search_song(keyword)
                elif api_name == "qq":
                    search_results = QQMusicApi.search_song(keyword)
                else:
                    search_results = KugouApi.search_hash(keyword)
                if not search_results:
                    continue
                # 只取前几条候选并按匹配度挑选，避免用错歌的歌词
                best = None
                for item in search_results[:3]:
                    candidate = self._fetch_song_detail(api_name, item, keywords)
                    if not candidate or not candidate.get("lyrics"):
                        continue
                    score = candidate.get("_match_score") or 0
                    if best is None or score > best[0]:
                        best = (score, candidate)
                if best:
                    cand = best[1]
                    kw_title = self._title_key(keywords.get("title", ""))
                    if kw_title and self._title_key(cand.get("title", "")) != kw_title:
                        logger.info("%s 候选歌名不匹配，跳过歌词", api_name)
                        continue
                    if best[0] < 8 and not kw_title:
                        continue
                    logger.info("歌词由 %s 补齐（匹配度 %.1f）", api_name, best[0])
                    return cand["lyrics"]
            except Exception as exc:  # noqa: BLE001
                logger.warning("%s 补齐歌词失败: %s", api_name, exc)
                continue
        return None

    def _scrape_by_api(self, api_name: str, keywords: Dict) -> Optional[Dict]:
        """
        使用指定的 API 刮削
        """
        keyword = keywords.get("keyword", "")
        try:
            if api_name == "apple":
                return self._scrape_apple(keywords)
            search_results = []
            if api_name == "cloud":
                search_results = NeteaseApi.search_song(keyword)
            elif api_name == "qq":
                search_results = QQMusicApi.search_song(keyword)
            elif api_name == "kugou":
                search_results = KugouApi.search_hash(keyword)
            if search_results:
                song_info = None
                if api_name == "cloud":
                    song_info = NeteaseApi.get_song_info(search_results[0]["idOrMd5"])
                elif api_name == "qq":
                    song_info = QQMusicApi.get_song_info(search_results[0]["idOrMd5"])
                elif api_name == "kugou":
                    song_info = KugouApi.get_song_info(search_results[0]["idOrMd5"])
                    if song_info and song_info.get("errcode") == 1002:
                        raise RateLimitException(
                            f"关键词 '{keyword}' 通过 {api_name} 触发风控"
                        )
                if song_info:
                    result_dict = self._song_info_to_dict(song_info, api_name)
                    result_dict["_id"] = search_results[0]["idOrMd5"]
                    return result_dict
        except RateLimitException:
            raise
        except Exception as e:
            logger.warning(f"关键词 '{keyword}' 通过 {api_name} 搜索失败: {e}")
        return None

    def _song_info_to_dict(self, song_info: Dict, source: str) -> Dict:
        """
        歌曲信息转换为字典
        """
        result = {
            "title": song_info["songName"],
            "artist": song_info["singer"],
            "album": song_info["album"],
            "album_artist": song_info["singer"],
            "year": song_info["year"],
            "track_num": song_info["trackNumber"][0]
            if song_info.get("trackNumber")
            else None,
            "lyrics": song_info.get("lyric"),
            "_source": source,
            "_has_cover": song_info.get("picBuffer") is not None
            and song_info.get("picBuffer").getvalue() != b"",
        }

        if song_info.get("picBuffer") and song_info.get("picBuffer").getvalue():
            result["_cover_data"] = base64.b64encode(
                song_info.get("picBuffer").getvalue()
            ).decode()

        # 缩略图只有 500px，这里记录该音源能取到的最高分辨率，供手动刮削标注；
        # 写入时再由 cover_service 重新下载原图，而不是直接写缩略图。
        caps = {"cloud": 2000, "qq": 1500, "kugou": 3000}
        side = int(song_info.get("picSide") or 0)
        cap = caps.get(source, 0)
        if side and cap:
            side = min(side, cap)
        result["_cover_max_side"] = side or cap or 500

        return result

    def search_all_apis(
        self,
        filename: str,
        current_meta: Dict,
        exclude_ids: List[str] = None,
        user_input: Dict = None,
    ) -> Dict[str, List[Dict]]:
        """
        批量搜索 API，优先使用 cloud，如果返回 0 条结果则使用 kugou
        每个API返回最多5条结果，按匹配度排序
        如果指定了 exclude_ids，则会排除这些歌曲ID后返回最多5条结果

        :param user_input: 用户输入的关键词（来自前端输入框），优先级最高
        """
        self._kugou_rate_limited = False
        keywords = self._build_search_keywords(
            filename, current_meta, user_input, exclude_ids
        )
        logger.info(f"批量搜索开始，关键词: {keywords.get('keyword', '')}")

        results = {"cloud": [], "qq": [], "kugou": []}

        # 优先使用 cloud API
        try:
            cloud_results = self._search_api_with_multiple_results("cloud", keywords)
            results["cloud"] = cloud_results
            logger.info(f"cloud API 返回 {len(cloud_results)} 条结果")
        except Exception as e:
            logger.warning(f"cloud API 批量搜索失败: {e}")
            results["cloud"] = []

        # 如果 cloud 返回 0 条结果，则使用 qq API
        if len(results["cloud"]) == 0:
            logger.info("cloud API 返回 0 条结果，尝试使用 qq API")
            try:
                qq_results = self._search_api_with_multiple_results("qq", keywords)
                results["qq"] = qq_results
                logger.info(f"qq API 返回 {len(qq_results)} 条结果")
            except Exception as e:
                logger.warning(f"qq API 批量搜索失败: {e}")
                results["qq"] = []
        else:
            logger.info("cloud API 有结果，不使用 qq API")

        # 如果 cloud 和 qq 均返回 0 条结果，则使用 kugou API
        if len(results["cloud"]) == 0 and len(results["qq"]) == 0:
            logger.info("cloud 和 qq API 均返回 0 条结果，尝试使用 kugou API")
            try:
                kugou_results = self._search_api_with_multiple_results(
                    "kugou", keywords
                )
                results["kugou"] = kugou_results
                logger.info(f"kugou API 返回 {len(kugou_results)} 条结果")
            except Exception as e:
                logger.warning(f"kugou API 批量搜索失败: {e}")
                results["kugou"] = []
        else:
            logger.info("cloud 或 qq API 有结果，不使用 kugou API")

        total = sum(len(v) for v in results.values())
        logger.info(f"批量搜索完成，总共返回 {total} 条结果")
        return results

    def search_one_api(
        self,
        filename: str,
        current_meta: Dict,
        api_name: str,
        exclude_ids: List[str] = None,
        user_input: Dict = None,
        limit: int = 10,
    ) -> List[Dict]:
        """只搜索指定的音乐源，返回该源的候选结果列表（按匹配度排序）。

        与 search_all_apis 不同，这里不会因为某个源已有结果而跳过其他源，
        用于让用户在某一个音乐源内查看全部候选标签并手动挑选。
        """
        if api_name not in self.api_order:
            return []
        self._kugou_rate_limited = False
        keywords = self._build_search_keywords(
            filename, current_meta, user_input, exclude_ids
        )
        logger.info(f"单源搜索开始 api={api_name}，关键词: {keywords.get('keyword', '')}")
        try:
            results = self._search_api_with_multiple_results(
                api_name, keywords, limit=limit
            )
        except Exception as e:
            logger.warning(f"单源搜索 {api_name} 失败: {e}")
            results = []
        for r in results:
            r["_api"] = api_name
        logger.info(f"单源搜索完成 api={api_name}，返回 {len(results)} 条结果")
        return results

    def _fetch_song_detail(
        self,
        api_name: str,
        search_result: Dict,
        keywords: Dict,
    ) -> Optional[Dict]:
        """
        获取单条歌曲详情（供多线程调用）
        """
        try:
            if api_name == "apple":
                result_dict = self._apple_item_to_dict(search_result)
                self._calculate_match_score(result_dict, keywords)
                return result_dict
            song_info = None
            if api_name == "cloud":
                song_info = NeteaseApi.get_song_info(search_result["idOrMd5"])
            elif api_name == "qq":
                song_info = QQMusicApi.get_song_info(search_result["idOrMd5"])
            elif api_name == "kugou":
                song_info = KugouApi.get_song_info(search_result["idOrMd5"])
                if song_info.get("errcode") == 1002:
                    self._kugou_rate_limited = True
                    return None
            if song_info:
                result_dict = self._song_info_to_dict(song_info, api_name)
                result_dict["_id"] = search_result["idOrMd5"]
                self._calculate_match_score(result_dict, keywords)
                return result_dict
        except Exception as e:
            logger.warning(f"获取 {api_name} 歌曲详情失败: {e}")
        return None

    def _search_api_with_multiple_results(
        self,
        api_name: str,
        keywords: Dict,
        limit: int = 5,
    ) -> List[Dict]:
        """
        搜索并返回最多 limit 条结果，按匹配度排序
        先收集所有关键词的搜索结果，然后统一评分排序取前 limit
        获取歌曲详情使用多线程并行
        exclude_ids 从 keywords 字典中获取
        """
        all_results = []
        keyword = keywords.get("keyword", "")
        exclude_ids = keywords.get("exclude_ids", [])
        # 如果有排除列表，需要获取更多结果以便排除后仍有足够的选择
        fetch_limit = 20 if exclude_ids else 10

        if api_name == "apple":
            # 搜索结果本身已包含全部标签字段，无需再逐条取详情
            try:
                for item in AppleMusicApi.search_song(keyword, limit=fetch_limit):
                    result = self._apple_item_to_dict(item)
                    self._calculate_match_score(result, keywords)
                    all_results.append(result)
            except Exception as exc:  # noqa: BLE001
                logger.warning("关键词 '%s' 通过 apple 搜索失败: %s", keyword, exc)
            all_results.sort(
                key=lambda x: x.get("_match_score", 0), reverse=True
            )
            all_results = all_results[:limit]
            for i, r in enumerate(all_results):
                r["_sort_index"] = i
            return all_results

        try:
            if api_name == "cloud":
                search_results = NeteaseApi.search_song(keyword)
                logger.info(f"{api_name} API 返回 {len(search_results)} 条结果")
            elif api_name == "qq":
                search_results = QQMusicApi.search_song(keyword)
                logger.info(f"{api_name} API 返回 {len(search_results)} 条结果")
            elif api_name == "kugou":
                search_results = KugouApi.search_hash(keyword)
                logger.info(f"{api_name} API 返回 {len(search_results)} 条结果")

            futures = [
                _SHARED_EXECUTOR.submit(
                    self._fetch_song_detail,
                    api_name,
                    sr,
                    keywords,
                )
                for sr in search_results[:fetch_limit]
            ]
            for future in as_completed(futures):
                result = future.result()
                if result:
                    all_results.append(result)

        except Exception as e:
            logger.warning(f"关键词 '{keyword}' 通过 {api_name} 搜索失败: {e}")

        if api_name == "kugou" and self._kugou_rate_limited:
            logger.warning(f"{api_name} API 触发风控，清空该API的所有结果")
            all_results = []

        # 按匹配度排序
        all_results = sorted(
            all_results, key=lambda x: x.get("_match_score", 0), reverse=True
        )

        # 排除列表：已在 _calculate_match_score 中通过扣分处理，
        # 排除项分数极低，排序后自然沉底，取前5条时会被淘汰

        # 返回最多 limit 条
        return_limit = limit
        all_results = all_results[:return_limit]
        for i, r in enumerate(all_results):
            r["_sort_index"] = i
        logger.debug(
            f"{api_name} API 搜索结果（按匹配度排序）: {[(r.get('title'), r.get('artist'), r.get('_match_score')) for r in all_results]}"
        )

        return all_results

    def scrape_artist_avatar(
        self, artist: str
    ) -> tuple[Optional[bytes], Optional[str]]:
        """
        刮削艺术家头像
        优先级：网易云 > QQ音乐
        Returns: (image_data, successful_artist_name) or (None, None) if all failed
        """
        artist_names = [a.strip() for a in artist.split(",")]
        image_data = None
        successful_artist = None

        for name in artist_names:
            if not name:
                continue
            try:
                image_data = NeteaseApi.download_artist_avatar(name)
                if image_data and len(image_data) >= 1000:
                    successful_artist = name
                    break
            except Exception as exc:
                logger.warning(f"netease api failed for artist '{name}': {exc}")
                continue

        if not image_data or len(image_data) < 1000:
            separators = ["/", "&", "\\", "、", ";"]
            for name in artist_names:
                if not name:
                    continue
                for sep in separators:
                    if sep in name:
                        fallback_name = name.split(sep)[0].strip()
                        if fallback_name and fallback_name != name:
                            try:
                                image_data = NeteaseApi.download_artist_avatar(
                                    fallback_name
                                )
                                if image_data and len(image_data) >= 1000:
                                    successful_artist = fallback_name
                                    logger.info(
                                        f"artist avatar fallback succeeded: '{name}' -> '{fallback_name}'"
                                    )
                                    break
                            except Exception as exc:
                                logger.warning(
                                    f"netease api fallback failed for artist '{fallback_name}': {exc}"
                                )
                            if image_data and len(image_data) >= 1000:
                                break
                if image_data and len(image_data) >= 1000:
                    break

        # QQ音乐兜底
        if not image_data or len(image_data) < 1000:
            logger.info("网易云未获取到歌手头像，尝试QQ音乐")
            for name in artist_names:
                if not name:
                    continue
                try:
                    image_data = QQMusicApi.download_artist_avatar(name)
                    if image_data and len(image_data) >= 1000:
                        successful_artist = name
                        logger.info(f"QQ音乐获取歌手头像成功: '{name}'")
                        break
                except Exception as exc:
                    logger.warning(f"qq api failed for artist '{name}': {exc}")
                    continue

            if not image_data or len(image_data) < 1000:
                separators = ["/", "&", "\\", "、", ";"]
                for name in artist_names:
                    if not name:
                        continue
                    for sep in separators:
                        if sep in name:
                            fallback_name = name.split(sep)[0].strip()
                            if fallback_name and fallback_name != name:
                                try:
                                    image_data = QQMusicApi.download_artist_avatar(
                                        fallback_name
                                    )
                                    if image_data and len(image_data) >= 1000:
                                        successful_artist = fallback_name
                                        logger.info(
                                            f"QQ音乐歌手头像fallback成功: '{name}' -> '{fallback_name}'"
                                        )
                                        break
                                except Exception as exc:
                                    logger.warning(
                                        f"qq api fallback failed for artist '{fallback_name}': {exc}"
                                    )
                                if image_data and len(image_data) >= 1000:
                                    break
                    if image_data and len(image_data) >= 1000:
                        break

        return image_data, successful_artist
