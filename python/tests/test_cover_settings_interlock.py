"""封面设置联锁：选「最高」即不压缩，体积上限归零。

后端归一化必须和 UI 保持一致，否则绕过界面直接写设置时仍会存下
一个不生效的体积上限，摘要与任务参数就会对不上。
"""

from repository.settings_repository import _sanitize_settings


def test_highest_forces_unlimited_size():
    out = _sanitize_settings({"cover": {"min_side": 0, "max_kb": 2048}})
    assert out["cover"]["min_side"] == 0
    assert out["cover"]["max_kb"] == 0
    assert out["cover"]["compress_oversize"] is False


def test_compressed_keeps_size_limit():
    out = _sanitize_settings({"cover": {"min_side": 1200, "max_kb": 2048}})
    assert out["cover"]["max_kb"] == 2048
    assert out["cover"]["compress_max_side"] == 1200
    assert out["cover"]["compress_oversize"] is True


def test_wash_cover_follows_same_rule():
    out = _sanitize_settings({"wash": {"cover": {"min_side": 0, "max_kb": 4096}}})
    assert out["wash"]["cover"]["max_kb"] == 0
    assert out["wash"]["cover"]["compress_oversize"] is False