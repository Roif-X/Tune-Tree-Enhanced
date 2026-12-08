"""刷洗破坏性动作（删除封面 / 删除歌词 / 清除全部内嵌元数据）的单元测试。"""

import services.wash_service as ws

SETTINGS = {
    "cover": {"cover_mode": "embed"},
    "tags": {},
    "lyrics": {"fill_missing": True, "overwrite": False},
    "sources": [],
}


def _track(**over):
    track = {
        "id": 7,
        "filename": "01.mp3",
        "title": "晴天",
        "artist": "周杰伦",
        "album": "叶惠美",
        "album_id": 3,
        "path": "/music/01.mp3",
        "pending": 0,
        "has_cover": 1,
        "has_lyrics": 1,
    }
    track.update(over)
    return track


def test_normalize_actions_keeps_destructive_and_drops_fills():
    result = ws.normalize_actions(
        {
            "cover_remove": True,
            "cover_missing": True,
            "lyrics_remove": True,
            "lyrics": True,
            "tags": True,
        }
    )
    assert result["cover_remove"] and result["lyrics_remove"]
    assert not result["cover_missing"]
    assert not result["lyrics"]
    assert result["tags"]


def test_strip_tags_overrides_everything():
    result = ws.normalize_actions(
        {
            "strip_tags": True,
            "cover_remove": True,
            "lyrics_remove": True,
            "cover_force": True,
            "tags": True,
            "lyrics": True,
        }
    )
    assert result["strip_tags"]
    for key in ("cover_remove", "lyrics_remove", "cover_force", "tags", "lyrics"):
        assert not result[key], key


def test_process_track_strip_clears_file_and_db(monkeypatch):
    calls = {"strip": [], "db": []}
    monkeypatch.setattr(ws, "strip_metadata", lambda path: calls["strip"].append(path))
    monkeypatch.setattr(
        ws, "update_track_metadata", lambda tid, fields: calls["db"].append((tid, fields))
    )
    monkeypatch.setattr(ws, "_refresh_track_stat", lambda tid, path: None)
    monkeypatch.setattr(ws, "recalc_pending", lambda tid: None)
    import services.scan_service as scan

    monkeypatch.setattr(scan, "_cleanup_orphaned_artists_albums", lambda lid: None)

    result = ws.process_track_metadata(_track(), {"strip_tags": True}, SETTINGS)

    assert result["changed"] is True
    assert "清除" in result["message"]
    assert calls["strip"] == ["/music/01.mp3"]
    fields = calls["db"][0][1]
    # 标签字段与内嵌封面/歌词标记一并清空
    assert fields["title"] is None and fields["artist"] is None
    assert fields["has_cover"] == 0 and fields["has_lyrics"] == 0
    # 必须断开旧专辑/艺术家关联，否则曲库预览仍挂在原专辑下
    assert fields["artist_id"] is None and fields["album_id"] is None


def test_refresh_track_stat_keeps_mtime_for_rescan(monkeypatch):
    """清理后只更新 size，不动 mtime，扫描才会重读并按新标签重建结构。"""
    import os
    from types import SimpleNamespace

    calls = []

    class FakeDB:
        def execute(self, sql, params):
            calls.append((sql, params))

    monkeypatch.setattr(ws.os, "stat", lambda path: SimpleNamespace(st_size=123))
    monkeypatch.setattr(ws, "get_db", lambda: FakeDB())

    ws._refresh_track_stat(3, "/music/a.mp3")

    sql = calls[0][0]
    assert "size=?" in sql and "mtime" not in sql


def test_process_track_deletes_cover_and_lyrics(monkeypatch):
    monkeypatch.setattr(ws, "remove_cover", lambda path: True)
    monkeypatch.setattr(ws, "write_lyrics", lambda path, text: None)
    db_updates = []
    monkeypatch.setattr(
        ws, "update_track_metadata", lambda tid, fields: db_updates.append(fields)
    )

    result = ws.process_track_metadata(
        _track(), {"cover_remove": True, "lyrics_remove": True}, SETTINGS
    )

    assert result["changed"] is True
    assert "删除内嵌封面" in result["message"]
    assert "删除歌词" in result["message"]
    assert {"has_cover": 0} in db_updates
    assert {"has_lyrics": 0} in db_updates


def test_cover_remove_skipped_when_cover_mode_is_folder(monkeypatch):
    """目录模式下「删除封面」只删 cover.jpg，不碰内嵌；内嵌曲目不算目标。"""
    settings = {**SETTINGS, "cover": {"cover_mode": "folder"}}
    state = ws._needs_destructive(_track(has_cover=1), {"cover_remove": True}, settings)
    assert state["cover"] is False


def test_no_destructive_target_when_nothing_to_delete():
    state = ws._needs_destructive(
        _track(has_cover=0, has_lyrics=0),
        {"cover_remove": True, "lyrics_remove": True},
        SETTINGS,
    )
    assert not state["cover"] and not state["lyrics"]