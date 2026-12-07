"""手动刮削封面：缩略图与最终写入分离。

回归点：
- 音源详情里的 `picBuffer` 是 500px 缩略图，只能用于界面预览；
- 每条候选要带 `_cover_max_side`，界面才能标注最高分辨率；
- Apple 搜索只返回封面地址，必须按「有封面」处理，写入时再下载原图；
- `/api/tracks/<id>/cover-fetch` 按挡位返回原图（必要时压缩），
  不允许把 500px 缩略图当成「原图」写进标签。
"""

import base64
import io

from PIL import Image

from services.metadata_scraper import MetadataScraper


def _jpeg(size=500, color=(30, 120, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _song_info(pic_side=0):
    return {
        "songName": "晴天",
        "singer": "周杰伦",
        "album": "叶惠美",
        "year": "2003",
        "trackNumber": (3, 11),
        "picBuffer": io.BytesIO(_jpeg(500)),
        "picSide": pic_side,
        "lyric": "",
    }


def test_thumbnail_is_500_but_max_side_reported():
    result = MetadataScraper()._song_info_to_dict(_song_info(pic_side=2000), "cloud")
    thumb = Image.open(io.BytesIO(base64.b64decode(result["_cover_data"])))
    assert thumb.size == (500, 500)
    assert result["_cover_max_side"] == 2000
    assert result["_has_cover"] is True


def test_qq_falls_back_to_source_cap():
    result = MetadataScraper()._song_info_to_dict(_song_info(pic_side=0), "qq")
    assert result["_cover_max_side"] == 1500


def test_apple_candidate_counts_as_cover_with_artwork_url():
    item = {
        "songName": "Never Our Fault",
        "singer": "Lucas Estrada",
        "album": "Never Our Fault",
        "idOrMd5": "https://is1-ssl.mzstatic.com/image/thumb/Music/abc/100x100bb.jpg",
        "_artwork": "https://is1-ssl.mzstatic.com/image/thumb/Music/abc/100x100bb.jpg",
        "_year": "2018",
        "_track_number": 1,
        "_track_count": 2,
    }
    result = MetadataScraper()._apple_item_to_dict(item)
    assert result["_has_cover"] is True
    assert "_cover_data" not in result  # 缩略图走地址，不再塞 base64
    assert "300x300bb" in result["_cover_url"]
    assert result["_cover_max_side"] == 3000


def test_cover_fetch_resizes_to_requested_tier(client, library, make_track, monkeypatch):
    track = make_track(name="01. Never Our Fault.mp3")
    original = _jpeg(1200)

    def fake_fetch(source, source_id, min_side=0):
        assert source == "cloud" and source_id == "12345"
        assert min_side == 0, "应始终取音源最高档，再压到挡位"
        return {
            "data": original,
            "mime": "image/jpeg",
            "width": 1200,
            "height": 1200,
            "source": "cloud",
            "url": "",
        }

    monkeypatch.setattr("services.cover_service.fetch_high_res_cover", fake_fetch)
    resp = client.post(
        f"/api/tracks/{track['id']}/cover-fetch",
        json={"source": "cloud", "id": "12345", "max_side": 600},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["width"] == 600 and data["height"] == 600
    assert len(base64.b64decode(data["data"])) < len(original)


def test_cover_fetch_rejects_unknown_source(client, library, make_track):
    track = make_track()
    resp = client.post(
        f"/api/tracks/{track['id']}/cover-fetch",
        json={"source": "spotify", "id": "x"},
    )
    assert resp.status_code == 400