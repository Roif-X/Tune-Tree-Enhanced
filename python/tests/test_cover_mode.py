"""封面模式（内嵌 / 目录封面 / 同时）与目录结构检测、目录整理的单元测试。"""

import os
from pathlib import Path

from models.db import get_db
from repository.settings_repository import (
    get_studio_settings,
    save_studio_settings,
    STUDIO_DEFAULTS,
)
from services.cover_policy import cover_blocked, structure_report, write_targets
from services.organize_service import organize_structure, plan_structure


def _set_mode(mode: str):
    settings = get_studio_settings()
    settings["cover"]["cover_mode"] = mode
    settings["wash"]["cover"]["cover_mode"] = mode
    return save_studio_settings(settings)


def test_default_cover_mode_is_embed():
    assert STUDIO_DEFAULTS["cover"]["cover_mode"] == "embed"
    assert STUDIO_DEFAULTS["wash"]["cover"]["cover_mode"] == "embed"
    assert "sync_folder_cover" not in STUDIO_DEFAULTS["cover"]


def test_legacy_flags_are_dropped_and_mode_falls_back(app_ctx):
    settings = get_studio_settings()
    settings["cover"]["sync_folder_cover"] = True
    settings["cover"]["embed_missing"] = False
    settings["cover"]["cover_mode"] = "nonsense"
    saved = save_studio_settings(settings)
    assert saved["cover"]["cover_mode"] == "embed"
    assert "sync_folder_cover" not in saved["cover"]
    assert "embed_missing" not in saved["cover"]


def test_write_targets():
    assert write_targets("embed") == (False, True)
    assert write_targets("folder") == (True, False)
    assert write_targets("both") == (True, True)


def test_structure_report_flags_root_level_track(library, make_track):
    make_track(name="01. 规范.mp3")  # artist/album/ 下，规范
    # 直接躺在音乐库根目录的孤单单曲
    stray = Path(library["path"]) / "02. 散落.mp3"
    stray.write_bytes(b"ID3\x03\x00\x00\x00")
    db = get_db()
    db.execute(
        "INSERT INTO tracks (path, filename, ext, size, mtime, ctime, title, artist,"
        " album, artist_id, album_id, library_id, has_cover, has_lyrics, organized,"
        " pending, scanned_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,0,0,0,0)",
        (
            str(stray),
            stray.name,
            "mp3",
            stray.stat().st_size,
            0,
            0,
            "散落",
            None,
            None,
            None,
            None,
            library["id"],
        ),
    )
    db.commit()

    report = structure_report(library["id"])
    assert report["bad"] == 1
    assert report["ok"] is False
    assert os.path.basename(report["samples"][0]["path"]) == "02. 散落.mp3"

    # 目录封面模式 + 不规范 → 禁用封面；内嵌模式不受影响
    _set_mode("folder")
    assert cover_blocked(get_studio_settings(), library["id"]) is not None
    _set_mode("embed")
    assert cover_blocked(get_studio_settings(), library["id"]) is None


def test_organize_moves_root_track_into_artist_album(library, make_track):
    make_track()
    src = Path(library["path"]) / "03. 归位测试.mp3"
    src.write_bytes(b"ID3\x03\x00\x00\x00")
    db = get_db()
    db.execute(
        "INSERT INTO tracks (path, filename, ext, size, mtime, ctime, title, artist,"
        " album, artist_id, album_id, library_id, track_num, has_cover, has_lyrics,"
        " organized, pending, scanned_at) VALUES (?,?,?,?,?,?,?,?,?,NULL,NULL,?,3,0,0,0,0,0)",
        (
            str(src),
            src.name,
            "mp3",
            src.stat().st_size,
            0,
            0,
            "归位测试",
            "新歌手",
            "新专辑",
            library["id"],
        ),
    )
    db.commit()

    plan = plan_structure(library["id"])
    assert plan["moved_tracks"] == 1
    assert plan["groups"][0]["dir"] == "新歌手/新专辑"

    result = organize_structure(library["id"])
    assert result["moved"] == 1
    assert not src.exists()
    target = Path(library["path"]) / "新歌手" / "新专辑" / "03. 归位测试.mp3"
    assert target.is_file()

    row = db.execute("SELECT * FROM tracks WHERE title='归位测试'").fetchone()
    assert row["path"] == str(target)
    assert row["album_id"] is not None and row["artist_id"] is not None

    # 归位后结构应当规范
    assert structure_report(library["id"])["bad"] == 0