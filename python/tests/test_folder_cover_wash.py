"""刷洗封面的口径：目录 / 内嵌 / 同时，三种模式各自判断「缺不缺」。

回归点：目录模式曾经用内嵌封面判断是否已有封面，导致「内嵌有图、目录没
cover.jpg」的专辑勾了「补全缺失封面」却什么都不做。
"""

import io
import os
from pathlib import Path

from mutagen.id3 import ID3
from PIL import Image

from models.db import get_db
from services import wash_service


def _jpeg(size=800):
    buf = io.BytesIO()
    Image.new("RGB", (size, size), (20, 120, 90)).save(buf, "JPEG")
    return buf.getvalue()


def _settings(mode):
    return {
        "cover": {
            "cover_mode": mode,
            "min_side": 1000,
            "max_kb": 2048,
            "compress_max_side": 1500,
            "jpeg_quality": 92,
        }
    }


def _album(track):
    return dict(
        get_db().execute("SELECT * FROM albums WHERE id=?", (track["album_id"],)).fetchone()
    )


def test_folder_mode_uses_embedded_cover_to_fill_missing_file(
    library, make_track, mp3_data, monkeypatch
):
    track = make_track(name="01. 只有内嵌.mp3", data=mp3_data, album="只有内嵌")
    wash_service.write_cover(track["path"], _jpeg(), "image/jpeg")
    db = get_db()
    db.execute("UPDATE tracks SET has_cover=1 WHERE id=?", (track["id"],))
    db.commit()

    cover_file = Path(track["path"]).parent / "cover.jpg"
    assert not cover_file.exists()
    album = _album(track)
    state = wash_service.current_album_cover(album, Path(library["path"]), "folder")
    assert state["exists"] is False
    assert wash_service._needs_cover_action(album, state, {"cover_missing": True}, _settings("folder")) == "missing"

    monkeypatch.setattr(wash_service, "_scrape_for_album", lambda a, s: (None, None))
    before = ID3(track["path"]).getall("APIC")[0].data
    result = wash_service.process_album_cover(
        album, "missing", {"cover_missing": True}, _settings("folder")
    )

    assert result["changed"] is True
    assert cover_file.exists()
    assert "沿用内嵌" in result["message"]
    # 目录模式只写 cover.jpg，内嵌原封不动
    assert ID3(track["path"]).getall("APIC")[0].data == before


def test_embed_mode_fills_missing_tag_from_folder_cover(
    library, make_track, mp3_data, monkeypatch
):
    track = make_track(name="01. 只有目录.mp3", data=mp3_data, album="只有目录")
    cover_file = Path(track["path"]).parent / "cover.jpg"
    cover_file.write_bytes(_jpeg())

    album = _album(track)
    state = wash_service.current_album_cover(album, Path(library["path"]), "embed")
    assert state["exists"] is False

    monkeypatch.setattr(wash_service, "_scrape_for_album", lambda a, s: (None, None))
    result = wash_service.process_album_cover(
        album, "missing", {"cover_missing": True}, _settings("embed")
    )
    assert result["changed"] is True
    assert "沿用目录" in result["message"]
    assert ID3(track["path"]).getall("APIC")
    assert cover_file.read_bytes() == _jpeg()  # 目录文件没被重写


def test_folder_mode_upgrade_judged_by_cover_file_not_embedded(
    library, make_track, mp3_data
):
    """目录模式必须按 cover.jpg 的边长判断升级，内嵌再大也不算数。"""
    track = make_track(name="01. 目录低清.mp3", data=mp3_data, album="目录低清")
    wash_service.write_cover(track["path"], _jpeg(3000), "image/jpeg")
    db = get_db()
    db.execute("UPDATE tracks SET has_cover=1 WHERE id=?", (track["id"],))
    db.commit()
    (Path(track["path"]).parent / "cover.jpg").write_bytes(_jpeg(500))

    album = _album(track)
    state = wash_service.current_album_cover(album, Path(library["path"]), "folder")
    assert state["exists"] is True
    assert max(state["folder"]["info"]["width"], state["folder"]["info"]["height"]) == 500
    assert wash_service._needs_cover_action(
        album, state, {"cover_upgrade": True}, _settings("folder")
    ) == "upgrade"
    # 内嵌 3000px，同样条件在内嵌口径下不需要升级
    embed_state = wash_service.current_album_cover(album, Path(library["path"]), "embed")
    assert wash_service._needs_cover_action(
        album, embed_state, {"cover_upgrade": True}, _settings("embed")
    ) is None


def test_both_mode_needs_both_locations(library, make_track, mp3_data):
    track = make_track(name="01. 双口径.mp3", data=mp3_data, album="双口径")
    wash_service.write_cover(track["path"], _jpeg(), "image/jpeg")
    db = get_db()
    db.execute("UPDATE tracks SET has_cover=1 WHERE id=?", (track["id"],))
    db.commit()

    album = _album(track)
    state = wash_service.current_album_cover(album, Path(library["path"]), "both")
    assert state["exists"] is False
    assert wash_service._needs_cover_action(
        album, state, {"cover_missing": True}, _settings("both")
    ) == "missing"


def test_both_mode_writes_folder_and_embed(library, make_track, mp3_data, monkeypatch):
    """同时模式必须两处都落：专辑 cover.jpg 与曲目内嵌 APIC。"""
    import base64

    track = make_track(name="01. 同时写.mp3", data=mp3_data, album="同时写")
    data = _jpeg(1000)
    monkeypatch.setattr(
        wash_service,
        "_scrape_for_album",
        lambda a, s: ({"_cover_data": base64.b64encode(data).decode(), "_source": "qq"}, None),
    )
    monkeypatch.setattr(
        wash_service,
        "fetch_high_res_cover",
        lambda source, source_id, side: {"data": data, "width": 1000, "height": 1000},
    )
    album = _album(track)
    result = wash_service.process_album_cover(
        album, "missing", {"cover_missing": True}, _settings("both")
    )

    assert result["changed"] is True
    cover_file = Path(track["path"]).parent / "cover.jpg"
    assert cover_file.exists()
    apic = ID3(track["path"]).getall("APIC")
    assert apic and apic[0].data == data


def test_both_mode_upgrade_judged_by_weaker_side(
    library, make_track, mp3_data
):
    """同时模式：内嵌 3000px、cover.jpg 500px，仍应判定为需要升级。"""
    track = make_track(name="01. 双口径低清.jpg.mp3", data=mp3_data, album="双口径低清")
    wash_service.write_cover(track["path"], _jpeg(3000), "image/jpeg")
    db = get_db()
    db.execute("UPDATE tracks SET has_cover=1 WHERE id=?", (track["id"],))
    db.commit()
    cover_file = Path(track["path"]).parent / "cover.jpg"
    cover_file.write_bytes(_jpeg(500))

    album = _album(track)
    state = wash_service.current_album_cover(album, Path(library["path"]), "both")
    assert state["exists"] is True
    assert state["min_side"] == 500
    assert state["max_side"] == 3000
    assert wash_service._needs_cover_action(
        album, state, {"cover_upgrade": True}, _settings("both")
    ) == "upgrade"