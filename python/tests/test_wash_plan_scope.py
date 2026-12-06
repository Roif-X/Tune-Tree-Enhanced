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
    # 造出来的曲目标题/艺术家/专辑都齐全，且 pending=0
    assert plan["affected_tagged"] == 3