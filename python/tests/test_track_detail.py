"""单曲详情接口：必须同时交代内嵌封面与目录封面的实况。

单曲模式点开曲目不再跳专辑，详情页要知道「当前口径」之外的封面情况，
否则内嵌模式下完全看不到专辑目录里其实有 cover.jpg。
"""

from pathlib import Path


def test_track_detail_reports_both_cover_sources(client, library, make_track, app_ctx, monkeypatch):
    track = make_track(name="01. 晴天.mp3")
    from models.db import get_db

    get_db().execute("UPDATE tracks SET has_cover=1 WHERE id=?", (track["id"],))
    monkeypatch.setattr(
        "services.studio_queries.embedded_cover_info",
        lambda path: {"exists": True, "side": 800, "kb": 120},
    )
    monkeypatch.setattr(
        "services.studio_queries._album_cover_path",
        lambda row, root: Path("/tmp/cover.jpg"),
    )
    monkeypatch.setattr(
        "services.studio_queries.cover_info",
        lambda path: {"exists": True, "side": 1200, "kb": 300},
    )

    resp = client.get(f"/api/tracks/{track['id']}")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["cover_mode"] in ("embed", "folder")
    assert data["embedded_cover"]["side"] == 800
    assert data["folder_cover"]["side"] == 1200
    assert isinstance(data["gaps"], list)


def test_track_detail_without_cover_is_explicit(client, library, make_track, monkeypatch):
    track = make_track()
    monkeypatch.setattr(
        "services.studio_queries.embedded_cover_info",
        lambda path: {"exists": False, "side": 0, "kb": 0},
    )
    monkeypatch.setattr("services.studio_queries._album_cover_path", lambda row, root: None)

    data = client.get(f"/api/tracks/{track['id']}").get_json()
    assert data["embedded_cover"]["exists"] is False
    assert data["folder_cover"]["exists"] is False