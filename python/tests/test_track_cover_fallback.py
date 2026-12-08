"""未归属专辑的曲目逐首抓封面：高匹配才写，低匹配跳过。"""

import base64

from repository.settings_repository import get_studio_settings
from services import wash_service


PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lwzJ0wAAAABJRU5ErkJggg=="
)


def _albumless_track(make_track, mp3_data):
    track = make_track(
        name="01. 胡思乱想-王菲.mp3", album="临时", artist="临时", data=mp3_data
    )
    from models.db import get_db

    get_db().execute(
        "UPDATE tracks SET album_id=NULL, artist_id=NULL, album=NULL, artist=NULL,"
        " title=NULL, has_cover=0 WHERE id=?",
        (track["id"],),
    )
    get_db().commit()
    return dict(
        get_db().execute("SELECT * FROM tracks WHERE id=?", (track["id"],)).fetchone()
    )


def test_track_cover_skips_low_match(library, make_track, mp3_data, monkeypatch):
    track = _albumless_track(make_track, mp3_data)
    calls = {}

    def fake_scrape(path, meta, sources, retry_below=50):
        calls["retry_below"] = retry_below
        return {"_match_percent": 35, "_source": "cloud", "_id": "x"}

    monkeypatch.setattr(wash_service.scraper, "scrape_with_priority", fake_scrape)
    result = wash_service.process_track_cover(
        track, "missing", get_studio_settings()
    )

    assert calls["retry_below"] == wash_service.TRACK_COVER_MIN_MATCH
    assert result["changed"] is False
    assert "35%" in result["message"]


def test_track_cover_writes_when_match_is_high(
    library, make_track, mp3_data, monkeypatch
):
    track = _albumless_track(make_track, mp3_data)

    monkeypatch.setattr(
        wash_service.scraper,
        "scrape_with_priority",
        lambda *a, **k: {"_match_percent": 88, "_source": "cloud", "_id": "x"},
    )
    monkeypatch.setattr(
        wash_service,
        "fetch_high_res_cover",
        lambda *a, **k: {"data": PNG_1PX, "mime": "image/png", "width": 1, "height": 1},
    )

    result = wash_service.process_track_cover(
        track, "missing", get_studio_settings()
    )

    assert result["changed"] is True
    assert "88%" in result["message"]
    row = wash_service.get_db().execute(
        "SELECT has_cover FROM tracks WHERE id=?", (track["id"],)
    ).fetchone()
    assert row["has_cover"] == 1