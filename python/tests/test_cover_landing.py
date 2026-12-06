"""封面落盘不能凭标签拼出的「计划目录」建目录。

库里未必按 {艺术家}/{专辑}/ 整理，artist_dir/album_dir 只是计划名。
扫描补封面时若照它拼路径并 mkdir，会在音乐库里凭空多出一串空目录。
"""

from pathlib import Path

from models.db import get_db
from services import scan_service
from utils.metadata import extract_cover_to_file, write_cover


def _set_planned_dirs(album_id: int, artist_dir: str, album_dir: str):
    db = get_db()
    db.execute(
        "UPDATE albums SET dir_name=? WHERE id=?", (album_dir, album_id)
    )
    db.execute(
        "UPDATE artists SET dir_name=? WHERE id=(SELECT artist_id FROM albums WHERE id=?)",
        (artist_dir, album_id),
    )
    db.commit()


def test_scan_writes_cover_next_to_track(library, make_track, mp3_data):
    # 目录封面已改为可选（封面模式 folder / both），默认只写内嵌
    from repository.settings_repository import get_studio_settings, save_studio_settings

    settings = get_studio_settings()
    settings["cover"]["cover_mode"] = "folder"
    save_studio_settings(settings)

    track = make_track(data=mp3_data)
    write_cover(track["path"], _jpeg(), "image/jpeg")
    get_db().execute("UPDATE tracks SET has_cover=1 WHERE id=?", (track["id"],))
    get_db().commit()
    _set_planned_dirs(track["album_id"], "计划艺术家", "计划专辑")

    scan_service._ensure_covers(library["path"], library["id"])

    real_dir = Path(track["path"]).parent
    assert (real_dir / "cover.jpg").is_file()
    assert not (Path(library["path"]) / "计划艺术家").exists()


def test_extract_cover_never_creates_dir(tmp_path, make_track, mp3_data):
    track = make_track(data=mp3_data)
    write_cover(track["path"], _jpeg(), "image/jpeg")
    missing = tmp_path / "不存在" / "cover.jpg"

    assert extract_cover_to_file(track["path"], str(missing)) is False
    assert not missing.parent.exists()


def _jpeg() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(buf, "JPEG")
    return buf.getvalue()