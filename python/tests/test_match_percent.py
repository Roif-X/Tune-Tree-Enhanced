"""匹配分百分比：按本次参与评分的字段满分归一化。"""

from services.metadata_scraper import MetadataScraper


def test_percent_is_full_when_all_text_fields_exact():
    scraper = MetadataScraper()
    keywords = {"title": "晴天", "artist": "周杰伦", "album": "叶惠美"}
    result = {"title": "晴天", "artist": "周杰伦", "album": "叶惠美"}

    scraper._calculate_match_score(result, keywords)

    assert result["_match_score"] == 24
    assert result["_match_score_max"] == 24
    assert result["_match_percent"] == 100


def test_percent_ignores_year_and_track_number():
    """百分比只看标题/艺术家/专辑；年份与音轨号仍计入排序原始分。"""
    scraper = MetadataScraper()
    keywords = {
        "title": "晴天",
        "artist": "周杰伦",
        "album": "叶惠美",
        "year": 2003,
        "track_num": 3,
    }
    result = {
        "title": "晴天",
        "artist": "周杰伦",
        "album": "叶惠美",
        "year": "2003",
        "track_num": "03",
    }

    scraper._calculate_match_score(result, keywords)

    assert result["_match_score"] == 33
    assert result["_match_score_max"] == 24
    assert result["_match_percent"] == 100


def test_percent_never_negative():
    scraper = MetadataScraper()
    keywords = {"title": "晴天", "artist": "周杰伦", "album": "叶惠美"}
    result = {"title": "青花瓷", "artist": "周杰伦", "album": "我很忙"}

    scraper._calculate_match_score(result, keywords)

    assert result["_match_score"] < 0
    assert result["_match_percent"] == 0