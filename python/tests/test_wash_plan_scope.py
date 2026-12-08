"""刷洗预览必须覆盖全量专辑。

`list_albums` 的 size 有 120 的分页上限，以前直接传 100000 只拿到第一页，
于是「缺失封面 700 首」在预览里只剩 104 首（正好是前 120 张专辑里缺封面的张数）。
"""

from repository.settings_repository import get_studio_settings
from services import wash_service


def test_plan_counts_all_missing_cover_albums(library, make_track):
    total = 130
    for i in range(total):
        make_track(name=f"01. T{i}.mp3", album=f"专辑{i:03d}", artist=f"艺术家{i:03d}")

    settings = get_studio_settings()
    actions = {"cover_missing": True}
    plan = wash_service.build_plan(
        {"mode": "filter", "filter": "missing_cover"}, actions, settings, library["id"]
    )

    assert plan["scope"]["albums"] == total
    assert plan["albums"] == total
    assert plan["total_steps"] == total


def test_plan_reports_affected_tracks(library, make_track):
    """受影响范围按曲目算：封面按专辑生效，专辑内每首都要计入。"""
    make_track(name="01. A.mp3", album="合辑甲", artist="艺术家甲")
    make_track(name="02. B.mp3", album="合辑甲", artist="艺术家甲")
    make_track(name="01. C.mp3", album="合辑乙", artist="艺术家乙")

    settings = get_studio_settings()
    plan = wash_service.build_plan(
        {"mode": "all"},
        {"cover_force": True},
        settings,
        library["id"],
    )

    assert plan["albums"] == 2
    assert plan["affected_albums"] == 2
    assert plan["affected_tracks"] == 3
    # 标签完整度用统一判据（标题/艺术家/专辑/年份/音轨号 + 待定/失败标记），
    # 这里断言不再依赖某个字段的具体取值，只要求两者互补。
    assert plan["affected_tagged"] + plan["affected_tags_incomplete"] == plan["affected_tracks"]


def test_folder_mode_affected_tracks_does_not_count_album_songs(library, make_track):
    """目录封面模式只落一张 cover.jpg，不能把专辑里的歌全算成「受影响曲目」。"""
    make_track(name="01. A.mp3", album="合辑甲", artist="艺术家甲")
    make_track(name="02. B.mp3", album="合辑甲", artist="艺术家甲")
    make_track(name="01. C.mp3", album="合辑乙", artist="艺术家乙")

    settings = get_studio_settings()
    settings.setdefault("cover", {})["cover_mode"] = "folder"
    plan = wash_service.build_plan(
        {"mode": "all"}, {"cover_force": True}, settings, library["id"]
    )

    assert plan["cover_mode"] == "folder"
    assert plan["affected_tracks"] == 0
    assert plan["affected_albums"] == 2
    assert plan["cover_folder_writes"] == 2
    assert plan["cover_embed_tracks"] == 0


def test_folder_mode_tag_tracks_not_counted_as_embed_cover(library, make_track):
    """目录模式只改标签的曲目，不能算进「内嵌封面」数量。"""
    make_track(name="01. A.mp3", album="合辑甲", artist="")
    make_track(name="02. B.mp3", album="合辑甲", artist="")

    settings = get_studio_settings()
    settings.setdefault("cover", {})["cover_mode"] = "folder"
    plan = wash_service.build_plan(
        {"mode": "all"}, {"cover_force": True, "tags": True}, settings, library["id"]
    )

    assert plan["cover_folder_writes"] == 1
    assert plan["cover_embed_tracks"] == 0
    assert plan["tag_tracks"] >= 1


def test_embed_mode_reports_albumless_tracks(library, make_track):
    """内嵌模式下未归属专辑的曲目按单曲逐首处理，预览要计入内嵌封面。"""
    track = make_track(name="01. 无标签.mp3", album="临时", artist="临时")
    from models.db import get_db

    get_db().execute(
        "UPDATE tracks SET album_id=NULL, artist_id=NULL, album=NULL, artist=NULL WHERE id=?",
        (track["id"],),
    )
    get_db().commit()

    settings = get_studio_settings()
    settings.setdefault("cover", {})["cover_mode"] = "embed"
    plan = wash_service.build_plan(
        {"mode": "all"}, {"cover_missing": True, "tags": True}, settings, library["id"]
    )

    assert plan["cover_mode"] == "embed"
    assert plan["cover_embed_tracks"] == 1
    assert plan["cover_albumless_tracks"] == 1
    assert any(item["kind"] == "track_cover" for item in plan["plan_items"])


def test_plan_items_are_counted_not_html_length(library, make_track):
    """「查看全部 N 项」必须按条目数判断，且清单要同时含封面与标签/歌词目标。"""
    total = 60
    for i in range(total):
        make_track(name=f"01. T{i:03d}.mp3", album=f"专辑{i:03d}", artist=f"艺术家{i:03d}")

    settings = get_studio_settings()
    plan = wash_service.build_plan(
        {"mode": "all"},
        {"cover_missing": True, "tags": True},
        settings,
        library["id"],
    )

    # 60 张专辑各 1 曲：封面至少 60 项，标签齐全与否另算
    assert plan["plan_total"] >= total
    assert len(plan["plan_samples"]) == 8
    assert plan["plan_total"] > len(plan["plan_samples"])
    assert plan["plan_truncated"] is False

    kinds = {item["kind"] for item in plan["plan_items"]}
    assert "cover" in kinds
    assert all("artist" in item and "title" in item and "action" in item
               for item in plan["plan_items"])
    # total_steps 与条目数一致，避免任务总量与预览不一致
    assert plan["total_steps"] == plan["plan_total"]