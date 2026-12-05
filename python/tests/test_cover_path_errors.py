"""封面路径解析的容错：目录名超长等文件系统错误不能让整个概况接口 500。

真实案例：`/app/music` 下某个艺术家目录名极长，`Path.is_file()` 抛
`OSError: [Errno 36] File name too long`，导致 `/api/studio/overview`
与 `/api/studio/albums` 全部返回 500。
"""

import pathlib
import sqlite3

from services.studio_queries import _album_cover_path


def _album_row(artist_dir: str, dir_name: str, cover_path=None):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    return db.execute(
        "SELECT ? AS cover_path, ? AS artist_dir, ? AS dir_name",
        (cover_path, artist_dir, dir_name),
    ).fetchone()


def test_long_path_returns_none(monkeypatch):
    row = _album_row("很长的艺术家目录" * 40, "We Are The World")

    def boom(self, *args, **kwargs):
        raise OSError(36, "File name too long")

    monkeypatch.setattr(pathlib.Path, "is_file", boom)
    assert _album_cover_path(row, pathlib.Path("/app/music")) is None


def test_missing_dirs_returns_none():
    row = _album_row("", "")
    assert _album_cover_path(row, pathlib.Path("/app/music")) is None


def test_normal_missing_cover_returns_none(tmp_path):
    row = _album_row("artist", "album")
    assert _album_cover_path(row, tmp_path) is None


def test_existing_cover_found(tmp_path):
    cover = tmp_path / "artist" / "album" / "cover.jpg"
    cover.parent.mkdir(parents=True)
    cover.write_bytes(b"\xff\xd8\xff" + b"\x00" * 32)
    row = _album_row("artist", "album")
    assert _album_cover_path(row, tmp_path) == cover