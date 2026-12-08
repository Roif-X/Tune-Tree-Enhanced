"""
文件名取用规则回归测试

覆盖 services/metadata_scraper.py 的 "A - B.ext" 解析：
- 历史行为（歌手 - 歌名）不得被破坏
- 歌名 - 歌手 在目录锚点或显式配置下能正确识别
- 音轨号前缀、多种横杠字符
- 用户输入 / 内嵌标签的优先级不受影响
"""

import pytest

import config
from services.metadata_scraper import MetadataScraper


@pytest.fixture
def scraper():
    return MetadataScraper()


@pytest.fixture(autouse=True)
def reset_order(monkeypatch):
    """每个用例都从默认的 auto 开始，避免配置泄漏到其它用例。"""
    monkeypatch.setattr(config, "TRACK_FILENAME_ORDER", "auto")
    # 默认不读真实曲库里的艺术家，避免用例之间互相影响
    import services.metadata_scraper as ms

    monkeypatch.setattr(ms, "_known_artist_keys", lambda: set())


def keywords(scraper, path, meta=None, user=None):
    return scraper._build_search_keywords(path, meta or {}, user or {})


def test_artist_title_without_anchor(scraper):
    """历史行为：无目录锚点时横杠前仍是歌手。"""
    r = keywords(scraper, "D:/Music/周杰伦 - 晴天.flac")
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"


def test_artist_title_with_dir_anchor_not_flipped(scraper):
    """目录锚点命中的是左段时，不得误翻成 title-artist。"""
    r = keywords(scraper, "D:/Music/周杰伦/叶惠美/周杰伦 - 晴天.flac")
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"


def test_title_artist_with_dir_anchor(scraper):
    """歌名-歌手：目录里的歌手名作锚点，命中的是右段。"""
    r = keywords(scraper, "D:/Music/周杰伦/叶惠美/晴天 - 周杰伦.flac")
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"


def test_dir_anchor_as_substring(scraper):
    """目录歌手名只是文件片段的一部分时也能识别。"""
    r = keywords(scraper, "D:/Music/周杰伦/叶惠美/晴天 - 周杰伦Live.flac")
    assert r["artist"] == "周杰伦Live"
    assert r["title"] == "晴天"


@pytest.mark.parametrize(
    "name",
    ["01 - 晴天 - 周杰伦.flac", "01. 晴天 - 周杰伦.flac", "01_晴天 - 周杰伦.flac"],
)
def test_track_number_prefix_stripped(scraper, name):
    """音轨号前缀不得被当成歌手。"""
    r = keywords(scraper, f"D:/Music/周杰伦/叶惠美/{name}")
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"
    assert r["track_num"] == 1


@pytest.mark.parametrize("dash", ["\u2013", "\u2014", "\uff0d"])
def test_other_dash_characters(scraper, dash):
    """en dash / em dash / 全角 hyphen 都按横杠处理。"""
    r = keywords(scraper, f"D:/Music/周杰伦/叶惠美/晴天 {dash} 周杰伦.flac")
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"


def test_ambiguous_without_anchor_keeps_legacy(scraper):
    """无锚点且两段都不像歌手时保持历史行为，不擅自猜测。"""
    r = keywords(scraper, "D:/Music/晴天 - 周杰伦.flac")
    assert r["artist"] == "晴天"
    assert r["title"] == "周杰伦"


def test_explicit_title_artist_config(monkeypatch, scraper):
    """显式配置可在无锚点的裸文件上强制按歌名-歌手解析。"""
    monkeypatch.setattr(config, "TRACK_FILENAME_ORDER", "title-artist")
    r = keywords(scraper, "D:/Music/晴天 - 周杰伦.flac")
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"


def test_explicit_artist_title_config_wins_over_anchor(monkeypatch, scraper):
    """显式配置优先级高于目录锚点推断。"""
    monkeypatch.setattr(config, "TRACK_FILENAME_ORDER", "artist-title")
    r = keywords(scraper, "D:/Music/周杰伦/叶惠美/晴天 - 周杰伦.flac")
    assert r["artist"] == "晴天"
    assert r["title"] == "周杰伦"


def test_user_input_wins_over_filename(scraper):
    """手动刮削填了歌手/歌名时，文件名规则完全不参与。"""
    r = keywords(
        scraper,
        "D:/Music/周杰伦/叶惠美/晴天 - 周杰伦.flac",
        user={"title": "晴天(Live)", "artist": "周杰伦"},
    )
    assert r["title"] == "晴天(Live)"
    assert r["artist"] == "周杰伦"


def test_embedded_tags_win_over_filename(scraper):
    """文件已有内嵌标签时不依赖文件名。"""
    r = keywords(
        scraper,
        "D:/Music/晴天 - 周杰伦.flac",
        meta={"title": "晴天", "artist": "周杰伦"},
    )
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"


def test_known_artist_anchor_supports_title_artist(scraper, monkeypatch):
    """无目录锚点时，用曲库已知艺术家判断 "歌名-歌手"。"""
    import services.metadata_scraper as ms

    monkeypatch.setattr(ms, "_known_artist_keys", lambda: {ms._name_key("王菲")})
    r = keywords(scraper, "D:/Music/胡思乱想-王菲.flac")
    assert r["artist"] == "王菲"
    assert r["title"] == "胡思乱想"


def test_known_artist_keeps_artist_title_when_left_matches(scraper, monkeypatch):
    import services.metadata_scraper as ms

    monkeypatch.setattr(ms, "_known_artist_keys", lambda: {ms._name_key("周杰伦")})
    r = keywords(scraper, "D:/Music/周杰伦-晴天.flac")
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"


def test_guess_filename_fields_for_manual_panel(scraper, monkeypatch):
    import services.metadata_scraper as ms

    monkeypatch.setattr(ms, "_known_artist_keys", lambda: {ms._name_key("王菲")})
    guess = scraper.guess_filename_fields("01. 胡思乱想-王菲.flac")
    assert guess["title"] == "胡思乱想"
    assert guess["artist"] == "王菲"
    assert guess["order"] == "title-artist"


def test_meta_title_fills_missing_artist_from_filename(scraper):
    """标签只有歌名时，用歌名定位文件名另一侧作为艺术家。"""
    r = keywords(scraper, "D:/Music/晴天 - 周杰伦.flac", meta={"title": "晴天"})
    assert r["title"] == "晴天"
    assert r["artist"] == "周杰伦"


def test_meta_artist_fills_missing_title_from_filename(scraper):
    """标签只有艺术家时，用艺术家定位文件名另一侧作为歌名。"""
    r = keywords(scraper, "D:/Music/晴天 - 周杰伦.flac", meta={"artist": "周杰伦"})
    assert r["artist"] == "周杰伦"
    assert r["title"] == "晴天"


def test_swapped_keywords_for_retry(scraper):
    kw = scraper._build_search_keywords("D:/Music/胡思乱想-王菲.flac", {})
    swapped = scraper._swapped_keywords(kw)
    assert swapped["title"] == kw["artist"]
    assert swapped["artist"] == kw["title"]
    assert swapped["keyword"].startswith(f'{kw["artist"]}|{kw["title"]}')
    # 用户填过字段就不再反序重搜
    kw2 = scraper._build_search_keywords(
        "D:/Music/胡思乱想-王菲.flac", {}, {"title": "胡思乱想", "artist": "王菲"}
    )
    assert scraper._swapped_keywords(kw2) is None


def test_plain_filename_no_dash(scraper):
    """没有横杠的纯文件名仍走原有兜底，不报错。"""
    r = keywords(scraper, "D:/Music/晴天.flac")
    assert r["title"] == "晴天"
