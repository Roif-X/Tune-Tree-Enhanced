"""目录浏览范围：Docker 里只看 /app/music，可用 MUSIC_BROWSE_ROOT 覆盖。

容器能看到整个文件系统，让用户在 / 里翻既不友好也容易误配；
浏览接口默认把范围钉在音乐挂载点上，越界时拉回根目录而不是报错。
"""

import os

from flask import Flask

from api import studio_routes


def _client():
    app = Flask(__name__)
    app.register_blueprint(studio_routes.studio_bp)
    return app.test_client()


def _headers():
    return {"X-Token": os.environ.get("ACCESS_KEY", "test-key")}


def test_restricted_to_root(tmp_path, monkeypatch):
    root = tmp_path / "music"
    (root / "专辑").mkdir(parents=True)
    monkeypatch.setenv("MUSIC_BROWSE_ROOT", str(root))
    c = _client()

    data = c.post("/api/studio/fs/list", json={}, headers=_headers()).get_json()
    assert data["path"] == str(root)
    assert data["parent"] is None
    assert data["root"] == str(root)
    assert [d["name"] for d in data["dirs"]] == ["专辑"]

    inside = c.post(
        "/api/studio/fs/list", json={"path": str(root / "专辑")}, headers=_headers()
    ).get_json()
    assert inside["path"] == str(root / "专辑")
    assert inside["parent"] == str(root)


def test_outside_clamped_back(tmp_path, monkeypatch):
    root = tmp_path / "music"
    root.mkdir()
    monkeypatch.setenv("MUSIC_BROWSE_ROOT", str(root))

    resp = _client().post(
        "/api/studio/fs/list", json={"path": str(tmp_path)}, headers=_headers()
    )
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["path"] == str(root)
    assert data.get("clamped") is True


def test_no_restriction_without_env(monkeypatch):
    monkeypatch.delenv("MUSIC_BROWSE_ROOT", raising=False)
    monkeypatch.setattr(studio_routes.os, "name", "nt")
    assert studio_routes._browse_root() is None