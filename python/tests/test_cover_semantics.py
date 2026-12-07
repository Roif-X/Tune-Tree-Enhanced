"""封面语义：内嵌标签优先，目录 cover.jpg 只是可选补充。

- 目录有 cover.jpg、标签里没有内嵌封面 → 仍算「缺失封面」
- 刷洗读取当前封面时，内嵌优先于同名目录文件
- 扫描进度可被外部读取
"""

import io
from pathlib import Path

from PIL import Image

from models.db import get_db
from services import scan_service, wash_service
from services.studio_queries import list_albums, list_album_tracks
from utils.metadata import write_cover


def _jpeg(size: int, color=(20, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buf, "JPEG")
    return buf.getvalue()


def test_folder_cover_alone_is_not_existing_cover(library, make_track, mp3_data):
    track = make_track(data=mp3_data, album="只有目录封面", artist="测试艺术家")
    (Path(track["path"]).parent / "cover.jpg").write_bytes(_jpeg(400))

    data = list_albums(library["id"], filter_key="missing_cover")
    item = next(i for i in data["items"] if i["id"] == track["album_id"])

    assert item["cover"]["exists"] is False
    assert item["cover"]["folder"] is True
    assert "missing_cover" in item["flags"]


def test_embedded_cover_counts_as_existing(library, make_track, mp3_data):
    track = make_track(data=mp3_data, album="有内嵌封面", artist="测试艺术家")
    write_cover(track["path"], _jpeg(600), "image/jpeg")
    get_db().execute("UPDATE tracks SET has_cover=1 WHERE id=?", (track["id"],))
    get_db().commit()

    data = list_albums(library["id"], filter_key="all")
    item = next(i for i in data["items"] if i["id"] == track["album_id"])

    assert item["cover"]["exists"] is True
    assert item["cover"]["embedded"] == 1


def test_wash_reads_embedded_before_folder(library, make_track, mp3_data):
    track = make_track(data=mp3_data, album="双封面", artist="测试艺术家")
    write_cover(track["path"], _jpeg(600), "image/jpeg")
    (Path(track["path"]).parent / "cover.jpg").write_bytes(_jpeg(300))
    get_db().execute("UPDATE tracks SET has_cover=1 WHERE id=?", (track["id"],))
    get_db().commit()

    album = {
        "id": track["album_id"],
        "title": "双封面",
        "artist_dir": "测试艺术家",
        "dir_name": "双封面",
    }
    state = wash_service.current_album_cover(album, Path(library["path"]))
    assert state["from"] == "embedded"
    assert state["info"]["width"] == 600


def test_album_tracks_carry_album_cover_state(library, make_track, mp3_data):
    """单曲模式下抽屉只能拿到曲目接口，专辑封面口径必须随接口一起返回。"""
    first = make_track(name="01 有封面.mp3", album="单曲口径", data=mp3_data)
    make_track(name="02 无封面.mp3", album="单曲口径", data=mp3_data)
    write_cover(first["path"], _jpeg(600), "image/jpeg")
    get_db().execute("UPDATE tracks SET has_cover=1 WHERE id=?", (first["id"],))
    get_db().commit()

    data = list_album_tracks(first["album_id"])
    album = data["album"]

    assert album is not None
    assert album["id"] == first["album_id"]
    assert album["track_count"] == 2
    # 两首里只有一首有内嵌封面：专辑级仍算缺失，但内嵌信息要能读到
    assert album["cover"]["exists"] is False
    assert album["cover"]["embedded"] == 1
    assert album["cover"]["embedded_side"] == 600
    # 专辑封面到底取的是哪一首，必须能说清楚（这里是 01 有封面.mp3）
    assert album["cover"]["embedded_track_id"] == first["id"]
    assert album["cover"]["embedded_track_title"] == "01 有封面"


def test_scan_progress_snapshot(library, make_track, mp3_data):
    make_track(data=mp3_data)
    scan_service.scan_library(library["path"], library_id=library["id"])
    progress = scan_service.get_scan_progress()
    assert progress["running"] is False
    assert progress["total"] >= 1
    assert progress["processed"] >= 1
    assert progress["percent"] == 100.0