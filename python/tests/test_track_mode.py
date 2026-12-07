"""曲库预览的单曲口径与「标签完整」统一判据。

此前曲库预览只有专辑口径，没有归属专辑的曲目完全看不到；「含完整标签」
又只判标题/艺术家/专辑，和曲库筛选项对不上。这里锁住三件事：
1. 判据集中在一处（tag_gaps），标题/艺术家/专辑/年份/音轨号缺一即不完整；
2. 单曲列表能列出所有曲目、能搜曲名、带 album_id 供跳转；
3. 专辑口径也能按曲名搜到专辑，并给出「标签不完整」计数。
"""

from models.db import get_db
from services import studio_queries


def _row(track_id):
    return get_db().execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()


def test_tag_gaps_checks_year_and_track_num(library, make_track):
    track = make_track(name="01. A.mp3", album="甲", artist="乙")
    gaps = studio_queries.tag_gaps(_row(track["id"]))
    assert "年份" in gaps  # 夹具没写 year
    assert "标题" not in gaps

    db = get_db()
    db.execute("UPDATE tracks SET year=2020, track_num=1 WHERE id=?", (track["id"],))
    db.commit()
    assert studio_queries.tag_gaps(_row(track["id"])) == []
    assert studio_queries.tag_complete(_row(track["id"])) is True


def test_tag_gaps_flags_pending(library, make_track):
    track = make_track(name="01. B.mp3", album="甲", artist="乙")
    db = get_db()
    db.execute(
        "UPDATE tracks SET year=2020, track_num=1, pending=1 WHERE id=?", (track["id"],)
    )
    db.commit()
    assert "待定" in studio_queries.tag_gaps(_row(track["id"]))


def test_list_tracks_search_and_filters(library, make_track):
    a = make_track(name="01. 晴天.mp3", album="叶惠美", artist="周杰伦")
    make_track(name="02. 东风破.mp3", album="叶惠美", artist="周杰伦")
    make_track(name="01. Hello.mp3", album="25", artist="Adele")

    data = studio_queries.list_tracks(library["id"], size=50)
    assert data["total"] == 3
    assert data["facets"]["all"] == 3
    # 夹具默认没有内嵌封面与歌词
    assert data["facets"]["missing_cover"] == 3
    assert data["facets"]["missing_lyrics"] == 3
    # 都缺年份，所以全部计为标签不完整
    assert data["facets"]["incomplete_tags"] == 3

    hit = studio_queries.list_tracks(library["id"], query="晴天")
    assert hit["total"] == 1
    assert hit["items"][0]["album_id"] == a["album_id"]
    assert hit["items"][0]["artist"] == "周杰伦"

    by_album = studio_queries.list_tracks(library["id"], query="叶惠美")
    assert by_album["total"] == 2


def test_list_albums_can_search_by_track_title(library, make_track):
    make_track(name="01. 唯一.mp3", album="十一月的萧邦", artist="周杰伦")
    make_track(name="01. Rolling.mp3", album="21", artist="Adele")

    data = studio_queries.list_albums(library["id"], query="唯一", size=24)
    assert data["total"] == 1
    assert data["items"][0]["title"] == "十一月的萧邦"
    assert data["items"][0]["query_track_hits"] == 1

    everything = studio_queries.list_albums(library["id"], filter_key="incomplete_tags")
    assert everything["total"] == 2


def test_list_albums_can_search_by_filename(library, make_track):
    """专辑模式也要认文件名：标签写坏了、只剩文件名可认的专辑得能搜到。"""
    track = make_track(name="07. Hidden Gem.flac", album="文件名专辑", artist="某人")
    db = get_db()
    db.execute("UPDATE tracks SET title=? WHERE id=?", ("正式标题", track["id"]))
    db.commit()

    data = studio_queries.list_albums(library["id"], query="Hidden", size=24)
    assert data["total"] == 1
    assert data["items"][0]["id"] == track["album_id"]
    assert data["items"][0]["query_track_hits"] == 1

    assert studio_queries.list_albums(library["id"], query="正式标题", size=24)["total"] == 1


def test_album_facets_are_consistent_with_track_facets(library, make_track):
    make_track(name="01. X.mp3", album="甲", artist="乙")
    make_track(name="01. Y.mp3", album="乙", artist="丙")

    albums = studio_queries.list_albums(library["id"])
    tracks = studio_queries.list_tracks(library["id"])
    assert albums["facets"]["incomplete_tags"] == tracks["facets"]["incomplete_tags"] == 2


def test_tracks_api_returns_items_with_album_id(client, library, make_track):
    track = make_track(name="01. 接口曲目.mp3", album="接口专辑", artist="接口艺术家")
    resp = client.get(
        "/api/studio/tracks?filter=all&q=接口曲目&size=10",
        headers={"X-Token": "test-access-key"},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["album_id"] == track["album_id"]
    assert "年份" in item["gaps"]