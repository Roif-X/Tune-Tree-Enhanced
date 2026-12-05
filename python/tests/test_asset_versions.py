"""首页静态资源版本号：必须自动跟随文件 mtime。

历史故障：改了 JS/CSS 却忘了 bump index.html 里的 `?v=`。
`/static/*` 是 immutable 长缓存，老浏览器会继续跑**旧模块**，而 HTML 已经是新的，
于是 inline onclick 报 `saveTtmlConfig is not defined` 之类（本次真实发生）。

修法：首页返回时把每个 `static/.../x.js?v=N` 按文件 mtime 重写，手写版本号只作兜底。
"""

import os
import re
from pathlib import Path

PY_DIR = Path(__file__).resolve().parents[1]


def _classic_html(client):
    resp = client.get("/classic")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    assert "no-cache" in (resp.headers.get("Cache-Control") or "")
    return resp.get_data(as_text=True)


def test_index_asset_versions_follow_file_mtime(client):
    html = _classic_html(client)
    pairs = re.findall(r'(static/(?:js|css)/[^"?]+)\?v=(\d+)', html)

    assert len(pairs) > 10, f"首页引用的静态资源太少，解析可能出错：{pairs[:3]}"

    bad = []
    for rel, version in pairs:
        path = PY_DIR / rel
        assert path.exists(), f"index.html 引用了不存在的资源：{rel}"
        mtime = int(os.path.getmtime(path))
        if int(version) != mtime:
            bad.append(f"{rel}: ?v={version} != mtime {mtime}")
    assert not bad, "静态资源版本号没有跟随文件 mtime：" + "; ".join(bad[:5])


def test_studio_assets_follow_file_mtime(client):
    """新版界面（/）同样按 mtime 重写 ?v=，无需手动 bump。"""
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    pairs = re.findall(r'(static/studio/[^"?]+\.(?:js|css))\?v=(\d+)', html)
    assert len(pairs) >= 5, f"Studio 页资源解析失败：{pairs[:3]}"

    bad = []
    for rel, version in pairs:
        path = PY_DIR / rel
        assert path.exists(), f"Studio 页引用了不存在的资源：{rel}"
        if int(version) != int(os.path.getmtime(path)):
            bad.append(rel)
    assert not bad, "Studio 页资源版本号没有跟随 mtime：" + "; ".join(bad[:5])


def test_settings_and_lyrics_modules_still_referenced(client):
    """曾出问题的两个模块必须在旧版首页被引用（且带版本号）。"""
    html = _classic_html(client)
    for name in ("settings.js", "lyrics-editor.js"):
        assert re.search(rf"static/js/modules/{re.escape(name)}\?v=\d+", html), f"{name} 未在首页引用"
