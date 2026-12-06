"""体积对比与版本信息的单元测试。"""

import os
import sqlite3
import time

from services.version_service import version_info
from services.wash_service import fmt_bytes, measure_tracks_bytes


def _write(tmp_path, name, size):
    path = tmp_path / name
    path.write_bytes(b"\0" * size)
    return str(path)


def test_measure_tracks_bytes_counts_real_files(tmp_path):
    a = _write(tmp_path, "a.mp3", 1000)
    b = _write(tmp_path, "b.mp3", 2500)
    result = measure_tracks_bytes([{"path": a}, {"path": b}])
    assert result["bytes"] == 3500
    assert result["files"] == 2
    assert result["missing"] == 0
    assert result["seconds"] >= 0


def test_measure_tracks_bytes_accepts_sqlite_row(tmp_path):
    path = _write(tmp_path, "c.mp3", 700)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT ? AS path", (path,)).fetchone()
    assert measure_tracks_bytes([row])["bytes"] == 700


def test_measure_tracks_bytes_skips_missing(tmp_path):
    result = measure_tracks_bytes([{"path": str(tmp_path / "nope.mp3")}, {}])
    assert result["bytes"] == 0
    assert result["missing"] == 2


def test_measure_detects_growth(tmp_path):
    path = _write(tmp_path, "d.flac", 500)
    before = measure_tracks_bytes([{"path": path}])
    time.sleep(0.01)
    with open(path, "ab") as fh:
        fh.write(b"\0" * 300)
    after = measure_tracks_bytes([{"path": path}])
    assert after["bytes"] - before["bytes"] == 300


def test_fmt_bytes():
    assert fmt_bytes(0) == "0 B"
    assert fmt_bytes(1024) == "1.0 KB"
    assert fmt_bytes(1024 * 1024 * 3 // 2) == "1.5 MB"


def test_version_info_prefers_env(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "v1.0.8")
    monkeypatch.setenv("BUILD_TIME", "2026-12-06T10:00:00Z")
    info = version_info()
    assert info["version"] == "v1.0.8"
    assert info["source"] == "image"
    assert info["build_time"].startswith("2026-12-06")


def test_version_info_local_fallback(monkeypatch):
    monkeypatch.delenv("APP_VERSION", raising=False)
    monkeypatch.delenv("BUILD_TIME", raising=False)
    info = version_info()
    # 本地源码：有 tag 时形如 v1.0.9-dev，没 tag 时直接 dev
    assert info["version"] == "dev" or info["version"].endswith("-dev")
    assert info["source"] == "source"