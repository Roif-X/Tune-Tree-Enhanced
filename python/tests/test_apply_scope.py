"""apply-scrape 的覆盖范围（scope）语义。

勾选字段 = 用音源值强制覆盖，音源没有值则清空本地；
未勾选字段 = 保持本地原值不碰。
"""

from utils.metadata import get_lyrics, read_metadata, write_lyrics, write_metadata


def _tags(path: str) -> dict:
    meta = read_metadata(path)
    return {k: meta.get(k) for k in ("title", "artist", "album", "year")}


def test_scope_only_writes_selected_fields(client, make_track, mp3_data, app_ctx):
    track = make_track("01. A.mp3", data=mp3_data)
    write_metadata(
        track["path"], {"title": "旧标题", "artist": "旧艺术家", "album": "旧专辑"}
    )

    resp = client.post(
        f"/api/tracks/{track['id']}/apply-scrape",
        json={"title": "新标题", "artist": "新艺术家", "scope": ["title"]},
    )

    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True
    tags = _tags(track["path"])
    assert tags["title"] == "新标题"
    assert tags["artist"] == "旧艺术家"
    assert tags["album"] == "旧专辑"


def test_scope_selected_field_without_source_clears_local(
    client, make_track, mp3_data, app_ctx
):
    """勾了歌词但音源没歌词：清空本地歌词，其余标签不动。"""
    track = make_track("01. B.mp3", data=mp3_data)
    write_metadata(track["path"], {"title": "标题", "artist": "艺术家"})
    write_lyrics(track["path"], "旧歌词")

    resp = client.post(
        f"/api/tracks/{track['id']}/apply-scrape",
        json={"title": "标题", "scope": ["title", "lyrics"]},
    )

    assert resp.status_code == 200
    assert resp.get_json()["lyrics_updated"] is True
    assert not get_lyrics(track["path"])
    assert _tags(track["path"])["artist"] == "艺术家"


def test_scope_selected_cover_without_source_removes_cover(
    client, make_track, mp3_data, app_ctx
):
    from PIL import Image
    import io

    from utils.metadata import write_cover

    track = make_track("01. C.mp3", data=mp3_data)
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (120, 30, 30)).save(buf, "JPEG")
    write_cover(track["path"], buf.getvalue(), "image/jpeg")

    resp = client.post(
        f"/api/tracks/{track['id']}/apply-scrape", json={"scope": ["cover"]}
    )

    assert resp.status_code == 200
    assert resp.get_json()["cover_updated"] is True
    assert read_metadata(track["path"]).get("has_cover") == 0