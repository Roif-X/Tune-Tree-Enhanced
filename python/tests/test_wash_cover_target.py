"""刷洗写封面：跟着曲目真实目录走，不再依赖标签生成的 artist_dir/album_dir。"""

import pathlib

from services import wash_service as ws


class _FakeDB:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))


def _album(album_id=1, artist_dir="长目录", dir_name="专辑"):
    return {"id": album_id, "artist_dir": artist_dir, "dir_name": dir_name, "title": "专辑"}


def test_album_track_dir_prefers_existing_file(tmp_path, monkeypatch):
    album_dir = tmp_path / "真实目录"
    album_dir.mkdir()
    track = album_dir / "01.mp3"
    track.write_bytes(b"")
    gone = tmp_path / "已删除" / "02.mp3"
    monkeypatch.setattr(
        ws, "get_tracks_by_album_id",
        lambda _id: [{"path": str(gone)}, {"path": str(track)}],
    )
    assert ws.album_track_dir(_album()) == album_dir


def test_album_track_dir_falls_back_to_parent(tmp_path, monkeypatch):
    old_dir = tmp_path / "旧目录"
    old_dir.mkdir()
    monkeypatch.setattr(ws, "get_tracks_by_album_id", lambda _id: [{"path": str(old_dir / "01.mp3")}])
    assert ws.album_track_dir(_album()) == old_dir


def test_album_track_dir_none_when_nothing_on_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "get_tracks_by_album_id", lambda _id: [{"path": str(tmp_path / "没了" / "01.mp3")}])
    assert ws.album_track_dir(_album()) is None


def test_write_cover_next_to_track(tmp_path, monkeypatch):
    album_dir = tmp_path / "真实目录"
    album_dir.mkdir()
    track = album_dir / "01.mp3"
    track.write_bytes(b"")
    monkeypatch.setattr(ws, "get_tracks_by_album_id", lambda _id: [{"path": str(track)}])
    fake = _FakeDB()
    monkeypatch.setattr(ws, "get_db", lambda: fake)

    target = ws._write_album_cover_file(_album(), b"\xff\xd8\xff", tmp_path)

    assert target == album_dir / "cover.jpg"
    assert target.read_bytes() == b"\xff\xd8\xff"
    assert fake.calls and "UPDATE albums SET cover_path" in fake.calls[0][0]


def test_write_cover_never_creates_planned_dir(tmp_path, monkeypatch):
    """曲目全不在盘上时跳过落盘，不能按 artist_dir/album_dir 凭空建目录。"""
    monkeypatch.setattr(ws, "get_tracks_by_album_id", lambda _id: [])
    fake = _FakeDB()
    monkeypatch.setattr(ws, "get_db", lambda: fake)

    target = ws._write_album_cover_file(_album(), b"\xff\xd8\xff", tmp_path)

    assert target is None
    assert not (tmp_path / "长目录").exists()
    assert not fake.calls


def test_read_cover_prefers_track_dir(tmp_path, monkeypatch):
    album_dir = tmp_path / "真实目录"
    album_dir.mkdir()
    cover = album_dir / "cover.jpg"
    cover.write_bytes(b"x")
    monkeypatch.setattr(ws, "get_tracks_by_album_id", lambda _id: [{"path": str(album_dir / "1.mp3")}])
    album = _album()
    album["cover_path"] = None
    assert ws.album_cover_path(album, tmp_path) == cover