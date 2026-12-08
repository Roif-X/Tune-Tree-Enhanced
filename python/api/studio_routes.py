"""
Tune Tree Studio API

面向新 WebUI 的聚合接口：概览、曲库预览、刮削中心、刷洗元数据、任务与日志。
所有接口沿用 X-Token 鉴权（与旧接口一致）。
"""

import copy
import hmac
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

from flask import Blueprint, jsonify, request

from config import ACCESS_KEY
from models.db import get_db
from repository.library_repository import (
    LibraryNotConfigured,
    delete_library,
    get_all_libraries,
    get_current_library_id,
    get_library_by_id,
    get_library_root,
    insert_library,
    require_library_root,
    set_current_library_id,
    update_library,
)
from repository.settings_repository import (
    STUDIO_DEFAULTS,
    get_studio_settings,
    save_studio_settings,
)
from repository.track_repository import (
    add_op_log,
    clear_op_logs,
    commit,
    get_op_logs,
    get_scan_meta,
    get_scan_status,
)
from services import job_service
from services import external_file_service
from services.studio_queries import (
    list_abnormal_tracks,
    list_album_tracks,
    list_albums,
    list_tracks,
    overview,
)
from services.wash_service import build_plan, run_wash
from services import watch_service

logger = logging.getLogger("tunetree")
studio_bp = Blueprint("studio", __name__)

SOURCE_LABELS = {
    "apple": "Apple Music",
    "qq": "QQ音乐",
    "cloud": "网易云音乐",
    "kugou": "酷狗音乐",
}


def _token_matches(token) -> bool:
    if not token:
        return False
    try:
        return hmac.compare_digest(str(token).encode(), ACCESS_KEY.encode())
    except (TypeError, ValueError):
        return False


def require_auth(handler):
    from functools import wraps

    @wraps(handler)
    def wrapper(*args, **kwargs):
        # ?token= 仅对 GET 开放：<img>/<audio> 等标签无法设置 X-Token 头，
        # 写操作走 URL 查询会把密钥写进访问日志/浏览器历史，故只认请求头。
        query_token = request.args.get("token") if request.method == "GET" else None
        token = request.headers.get("X-Token") or query_token
        if not _token_matches(token):
            return jsonify({"error": "unauthorized", "message": "访问密钥无效"}), 401
        return handler(*args, **kwargs)

    return wrapper


@studio_bp.errorhandler(LibraryNotConfigured)
def _handle_not_configured(exc):
    return (
        jsonify(
            {
                "error": "library_not_configured",
                "message": str(exc) or "当前音乐库未配置可用路径，请先在设置中配置",
            }
        ),
        409,
    )


def _int_arg(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _cover_mode_arg() -> str | None:
    """曲库预览的封面口径只影响本次展示，不写回 settings。"""
    value = (request.args.get("cover_mode") or "").strip()
    return value if value in ("embed", "folder", "both") else None


# --------------------------------------------------------------------------
# 概览 / 曲库
# --------------------------------------------------------------------------
@studio_bp.route("/api/studio/overview")
@require_auth
def api_overview():
    library_id = get_current_library_id()
    data = overview(library_id)
    data["updated_at"] = time.time()
    data["sources"] = [
        {"key": key, "label": SOURCE_LABELS[key]}
        for key in ("apple", "qq", "cloud", "kugou")
    ]
    return jsonify(data)


@studio_bp.route("/api/studio/albums")
@require_auth
def api_albums():
    library_id = get_current_library_id()
    result = list_albums(
        library_id,
        filter_key=request.args.get("filter", "all"),
        query=request.args.get("q", ""),
        sort=request.args.get("sort", "artist"),
        page=_int_arg("page", 1, 1, 100000),
        size=_int_arg("size", 24, 1, 120),
        mode=_cover_mode_arg(),
    )
    return jsonify(result)


@studio_bp.route("/api/studio/albums/<int:album_id>/tracks")
@require_auth
def api_album_tracks(album_id: int):
    return jsonify(list_album_tracks(album_id))


@studio_bp.route("/api/studio/tracks")
@require_auth
def api_tracks():
    """单曲口径的曲库列表：可按筛选/搜索分页，带 album_id 供前端跳转专辑。"""
    result = list_tracks(
        get_current_library_id(),
        filter_key=request.args.get("filter", "all"),
        query=request.args.get("q", ""),
        sort=request.args.get("sort", "artist"),
        page=_int_arg("page", 1, 1, 100000),
        size=_int_arg("size", 50, 1, 200),
        mode=_cover_mode_arg(),
    )
    return jsonify(result)


@studio_bp.route("/api/studio/abnormal")
@require_auth
def api_abnormal():
    limit = _int_arg("limit", 200, 1, 1000)
    data = list_abnormal_tracks(get_current_library_id(), limit=limit)
    return jsonify(data)


# --------------------------------------------------------------------------
# 刮削中心设置
# --------------------------------------------------------------------------
@studio_bp.route("/api/studio/settings", methods=["GET"])
@require_auth
def api_get_settings():
    settings = get_studio_settings()
    return jsonify(
        {
            "settings": settings,
            "defaults": STUDIO_DEFAULTS,
            "sources": [
                {"key": key, "label": SOURCE_LABELS[key]} for key in SOURCE_LABELS
            ],
            "paths": {
                "library_root": str(get_library_root() or ""),
            },
        }
    )


@studio_bp.route("/api/studio/settings", methods=["POST"])
@require_auth
def api_save_settings():
    payload = request.get_json(force=True, silent=True) or {}
    patch = payload.get("settings", payload)

    # 监视目录先做存在性校验，避免保存一个永远无法命中的路径
    watch_dirs = ((patch.get("auto") or {}).get("watch_dirs")) or []
    invalid = []
    for item in watch_dirs:
        path = item.get("path") if isinstance(item, dict) else item
        if not path:
            continue
        if not os.path.isdir(str(path)):
            invalid.append(str(path))
    if invalid:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "invalid_watch_dirs",
                    "message": "以下监视目录不存在或不可访问：" + "；".join(invalid),
                }
            ),
            400,
        )

    saved = save_studio_settings(patch)
    commit()
    watch_service.wake()
    return jsonify({"ok": True, "settings": saved})


@studio_bp.route("/api/studio/settings/reset", methods=["POST"])
@require_auth
def api_reset_settings():
    saved = save_studio_settings(STUDIO_DEFAULTS)
    commit()
    return jsonify({"ok": True, "settings": saved})


# --------------------------------------------------------------------------
# 刷洗 / 刮削任务
# --------------------------------------------------------------------------
def _validate_actions(raw: dict) -> dict:
    keys = (
        "cover_missing",
        "cover_upgrade",
        "cover_compress",
        "cover_force",
        "cover_embed_all",
        "tags",
        "lyrics",
        # 破坏性清理
        "cover_remove",
        "lyrics_remove",
        "strip_tags",
    )
    return {key: bool((raw or {}).get(key)) for key in keys}


def _wash_settings(settings: dict) -> dict:
    """把刷洗专用参数覆盖到设置副本上：手动刷洗手动参数独立，不联动刮削中心。"""
    effective = copy.deepcopy(settings)
    wash = settings.get("wash") or {}
    wash_cover = wash.get("cover") or {}
    effective["cover"] = {**effective.get("cover", {}), **wash_cover}
    # 「覆盖已有更清晰的封面」只属于刮削中心，手动刷洗不继承
    effective["cover"].pop("overwrite_clearer", None)
    effective["tags"] = {**effective.get("tags", {}), **(wash.get("tags") or {})}
    effective["lyrics"] = {**effective.get("lyrics", {}), **(wash.get("lyrics") or {})}
    if wash.get("sources"):
        effective["sources"] = list(wash["sources"])
    return effective


# 预览进度：前端带 token，生成期间轮询这里显示「已扫描 / 总数」
_WASH_PREVIEW_PROGRESS: dict = {}


def _preview_progress_put(token, phase, processed, total):
    if not token:
        return
    _WASH_PREVIEW_PROGRESS[token] = {
        "phase": phase,
        "processed": int(processed or 0),
        "total": int(total or 0),
        "updated_at": time.time(),
    }
    # 顺手清掉 10 分钟前的残留，避免内存里越攒越多
    cutoff = time.time() - 600
    for key in [k for k, v in _WASH_PREVIEW_PROGRESS.items()
                if v.get("updated_at", 0) < cutoff]:
        _WASH_PREVIEW_PROGRESS.pop(key, None)


@studio_bp.route("/api/studio/wash/preview/progress")
@require_auth
def api_wash_preview_progress():
    token = request.args.get("token") or ""
    data = _WASH_PREVIEW_PROGRESS.get(token)
    if not data:
        return jsonify({"ok": True, "phase": "unknown", "processed": 0, "total": 0})
    return jsonify({"ok": True, **data})


@studio_bp.route("/api/studio/wash/preview", methods=["POST"])
@require_auth
def api_wash_preview():
    payload = request.get_json(force=True, silent=True) or {}
    scope = payload.get("scope") or {"mode": "filter", "filter": "missing_cover"}
    actions = _validate_actions(payload.get("actions") or {})
    if not any(actions.values()):
        return jsonify({"ok": False, "message": "请至少选择一项刷洗内容"}), 400

    token = str(payload.get("token") or "")
    settings = _wash_settings(get_studio_settings())
    plan = build_plan(
        scope,
        actions,
        settings,
        get_current_library_id(),
        progress=lambda phase, processed, total: _preview_progress_put(
            token, phase, processed, total
        ),
    )
    plan["ok"] = True
    plan["actions"] = actions
    return jsonify(plan)


@studio_bp.route("/api/studio/wash/run", methods=["POST"])
@require_auth
def api_wash_run():
    payload = request.get_json(force=True, silent=True) or {}
    scope = payload.get("scope") or {}
    actions = _validate_actions(payload.get("actions") or {})
    if not any(actions.values()):
        return jsonify({"ok": False, "message": "请至少选择一项刷洗内容"}), 400
    if job_service.is_type_running("wash"):
        return (
            jsonify({"ok": False, "message": "已有刷洗任务正在运行，请稍后再试"}),
            409,
        )

    settings = _wash_settings(get_studio_settings())
    library_id = get_current_library_id()

    # 先做一次轻量预览，用于任务总量与「无内容」提示
    plan = build_plan(scope, actions, settings, library_id)
    if plan["total_steps"] == 0:
        return jsonify({"ok": False, "message": "按当前条件没有需要刷洗的条目"}), 400

    title = payload.get("title") or "刷洗元数据"
    job = job_service.create_job("wash", title, total=plan["total_steps"],
                                 library_id=library_id)
    job.log(
        f"计划：封面 {plan['albums']} 张、曲目 {plan['tracks']} 首；"
        f"预计可释放 {round(plan['saved_bytes_estimate'] / 1024 / 1024, 1)} MB"
    )

    job_service.run_job(
        job,
        lambda job_obj: run_wash(job_obj, scope, actions, settings, library_id),
    )
    job_service.cleanup_finished()
    return jsonify({"ok": True, "job": job.snapshot(), "plan": plan})


@studio_bp.route("/api/studio/scrape/run", methods=["POST"])
@require_auth
def api_scrape_run():
    payload = request.get_json(force=True, silent=True) or {}
    scope = payload.get("scope") or {"mode": "filter", "filter": "missing_cover"}
    settings = get_studio_settings()

    actions = {
        "cover_missing": True,
        "cover_upgrade": bool(settings["cover"].get("overwrite_clearer")),
        "cover_compress": bool(settings["cover"].get("compress_oversize")),
        "tags": bool(settings["tags"].get("fill_missing")),
        "lyrics": bool(settings["lyrics"].get("fill_missing")),
    }
    # 顶部「处理范围」：关掉的类别本次不处理（封面/歌词/其他元数据）
    segments = payload.get("segments") or {}
    if segments.get("cover") is False:
        for key in ("cover_missing", "cover_upgrade", "cover_compress"):
            actions[key] = False
    if segments.get("lyrics") is False:
        actions["lyrics"] = False
    if segments.get("tags") is False:
        actions["tags"] = False
    if job_service.is_type_running("wash"):
        return (
            jsonify({"ok": False, "message": "已有刷洗任务正在运行，请稍后再试"}),
            409,
        )

    library_id = get_current_library_id()
    plan = build_plan(scope, actions, settings, library_id)
    if plan["total_steps"] == 0:
        return jsonify({"ok": False, "message": "按当前条件没有需要刮削的条目"}), 400

    job = job_service.create_job(
        "wash", payload.get("title") or "刮削中心 · 批量刮削",
        total=plan["total_steps"], library_id=library_id,
    )
    job.log(f"按音源顺序 {' > '.join(settings['sources'])} 刮削")
    job_service.run_job(
        job,
        lambda job_obj: run_wash(job_obj, scope, actions, settings, library_id),
    )
    job_service.cleanup_finished()
    return jsonify({"ok": True, "job": job.snapshot(), "plan": plan})


# --------------------------------------------------------------------------
# 任务与日志
# --------------------------------------------------------------------------
@studio_bp.route("/api/studio/jobs")
@require_auth
def api_jobs():
    return jsonify(
        {
            "running": job_service.list_running(),
            "history": job_service.list_history(
                limit=_int_arg("limit", 30, 1, 200),
                library_id=get_current_library_id(),
            ),
        }
    )


@studio_bp.route("/api/studio/jobs/<job_id>")
@require_auth
def api_job_detail(job_id: str):
    job = job_service.get_job(job_id)
    if not job:
        return jsonify({"error": "not_found", "message": "任务不存在或已过期"}), 404
    return jsonify(job.snapshot())


@studio_bp.route("/api/studio/jobs/<job_id>/cancel", methods=["POST"])
@require_auth
def api_job_cancel(job_id: str):
    ok = job_service.cancel_job(job_id)
    if not ok:
        return jsonify({"ok": False, "message": "任务不存在"}), 404
    return jsonify({"ok": True, "message": "已请求取消"})


@studio_bp.route("/api/studio/logs")
@require_auth
def api_logs():
    limit = _int_arg("limit", 200, 1, 500)
    log_type = (request.args.get("type") or "").strip()
    rows = get_op_logs(limit, library_id=get_current_library_id())
    items = [dict(row) for row in rows]
    if log_type:
        items = [item for item in items if log_type in (item.get("op_type") or "")]
    return jsonify({"items": items, "types": sorted({i.get("op_type") or "" for i in items})})


@studio_bp.route("/api/studio/logs", methods=["DELETE"])
@require_auth
def api_clear_logs():
    clear_op_logs(library_id=get_current_library_id())
    commit()
    return jsonify({"ok": True})


@studio_bp.route("/api/studio/status")
@require_auth
def api_status():
    scan = get_scan_status()
    elapsed = 0
    if scan.get("scanning") and scan.get("start_time"):
        elapsed = int(time.time() - scan["start_time"])
    from services.scan_service import get_scan_progress

    settings = get_studio_settings()
    return jsonify(
        {
            "scanning": bool(scan.get("scanning")),
            "scan_elapsed_seconds": elapsed,
            "scan_progress": get_scan_progress(),
            "last_scan": get_scan_meta("last_scan") or "",
            "auto_watch": {
                "enabled": bool(settings["auto"].get("enabled")),
                "dirs": settings["auto"].get("watch_dirs", []),
                "interval_minutes": settings["auto"].get("interval_minutes", 15),
            },
            "library_root": str(get_library_root() or ""),
            "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )


@studio_bp.route("/api/studio/watch/check", methods=["POST"])
@require_auth
def api_watch_check():
    """立即检查一次监视目录（用于「刮削中心」的手动验证）。"""
    try:
        watch_service.tick(force=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("手动触发监视检查失败: %s", exc)
        return jsonify({"ok": False, "message": str(exc)}), 500
    return jsonify({"ok": True, "message": "已触发一次监视检查"})


# --------------------------------------------------------------------------
# 音乐库管理（多库切换 / 统一管理）
# --------------------------------------------------------------------------
def _clean_library_path(raw: str) -> str:
    path = str(raw or "").strip().strip('"').strip("'")
    if not path:
        raise ValueError("请填写音乐库目录")
    try:
        resolved = Path(path).expanduser()
    except OSError as exc:
        raise ValueError(f"路径无法解析：{exc}") from exc
    if not resolved.is_dir():
        raise ValueError("目录不存在或不可读")
    return str(resolved)


@studio_bp.route("/api/studio/libraries")
@require_auth
def api_studio_libraries():
    db = get_db()
    track_counts = {
        row["library_id"]: row["c"]
        for row in db.execute(
            "SELECT library_id, COUNT(*) AS c FROM tracks GROUP BY library_id"
        ).fetchall()
    }
    album_counts = {
        row["library_id"]: row["c"]
        for row in db.execute(
            "SELECT library_id, COUNT(*) AS c FROM albums GROUP BY library_id"
        ).fetchall()
    }
    current_id = get_current_library_id()
    items = []
    for lib in get_all_libraries():
        path = lib["path"] or ""
        items.append(
            {
                "id": lib["id"],
                "name": lib["name"],
                "path": path,
                "is_default": bool(lib["is_default"]),
                "is_current": lib["id"] == current_id,
                "path_exists": bool(path) and os.path.isdir(path),
                "tracks": track_counts.get(lib["id"], 0),
                "albums": album_counts.get(lib["id"], 0),
            }
        )
    return jsonify(
        {
            "items": items,
            "current_id": current_id,
            "current_root": str(get_library_root() or ""),
        }
    )


@studio_bp.route("/api/studio/libraries", methods=["POST"])
@require_auth
def api_studio_library_create():
    payload = request.get_json(force=True, silent=True) or {}
    name = str(payload.get("name") or "").strip()
    try:
        path = _clean_library_path(payload.get("path"))
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    if not name:
        name = Path(path).name or path

    exists = next(
        (lib for lib in get_all_libraries() if (lib["path"] or "") == path), None
    )
    if exists:
        if payload.get("activate"):
            set_current_library_id(exists["id"])
        return jsonify(
            {"ok": True, "id": exists["id"], "message": "该目录已在音乐库列表中"}
        )

    new_id = insert_library(name, path, is_default=0, needs_config=0)
    if payload.get("activate") or get_current_library_id() is None:
        set_current_library_id(new_id)
    add_op_log(
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "library",
        f"新增音乐库「{name}」：{path}",
        library_id=get_current_library_id(),
    )
    commit()
    return jsonify({"ok": True, "id": new_id})


@studio_bp.route("/api/studio/libraries/<int:library_id>", methods=["PATCH"])
@require_auth
def api_studio_library_update(library_id: int):
    lib = get_library_by_id(library_id)
    if not lib:
        return jsonify({"ok": False, "message": "音乐库不存在"}), 404
    payload = request.get_json(force=True, silent=True) or {}
    fields = {}
    if "name" in payload:
        name = str(payload.get("name") or "").strip()
        if not name:
            return jsonify({"ok": False, "message": "名称不能为空"}), 400
        fields["name"] = name
    if "path" in payload:
        try:
            fields["path"] = _clean_library_path(payload.get("path"))
        except ValueError as exc:
            return jsonify({"ok": False, "message": str(exc)}), 400
        fields["needs_config"] = 0
    if not fields:
        return jsonify({"ok": True, "message": "没有需要修改的内容"})
    update_library(library_id, **fields)
    return jsonify({"ok": True})


@studio_bp.route("/api/studio/libraries/<int:library_id>/switch", methods=["POST"])
@require_auth
def api_studio_library_switch(library_id: int):
    lib = get_library_by_id(library_id)
    if not lib:
        return jsonify({"ok": False, "message": "音乐库不存在"}), 404
    if not lib["path"] or not os.path.isdir(lib["path"]):
        return jsonify(
            {"ok": False, "message": "该音乐库目录不存在，请先修改路径"}
        ), 400
    set_current_library_id(library_id)
    add_op_log(
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "library",
        f"切换到音乐库「{lib['name']}」",
        library_id=library_id,
    )
    commit()
    return jsonify({"ok": True, "id": library_id})


@studio_bp.route("/api/studio/libraries/<int:library_id>", methods=["DELETE"])
@require_auth
def api_studio_library_delete(library_id: int):
    lib = get_library_by_id(library_id)
    if not lib:
        return jsonify({"ok": False, "message": "音乐库不存在"}), 404
    if lib["is_default"]:
        return jsonify({"ok": False, "message": "默认音乐库不可移除"}), 400
    if library_id == get_current_library_id():
        return jsonify(
            {"ok": False, "message": "当前正在使用的音乐库不能移除，请先切换到其他库"}
        ), 400
    delete_library(library_id)
    add_op_log(
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "library",
        f"移除音乐库「{lib['name']}」（仅移除索引记录，不删除文件）",
        library_id=get_current_library_id(),
    )
    commit()
    return jsonify({"ok": True, "message": "已移除，磁盘文件未受影响"})


# --------------------------------------------------------------------------
# 库外单文件处理
# --------------------------------------------------------------------------
def _browse_root() -> Path | None:
    """目录浏览的可视根目录。

    Docker 部署时容器里能看到整个文件系统，但用户只关心挂载进来的音乐库，
    因此默认把浏览范围限定在 /app/music。本地运行时不做限制；
    需要自定义时可用环境变量 MUSIC_BROWSE_ROOT 覆盖。
    """
    raw = (os.environ.get("MUSIC_BROWSE_ROOT") or "").strip()
    if raw:
        try:
            root = Path(raw).expanduser()
            return root.resolve() if root.is_dir() else None
        except (OSError, ValueError):
            return None
    default = Path("/app/music")
    if os.name != "nt" and default.is_dir():
        try:
            return default.resolve()
        except (OSError, ValueError):
            return None
    return None


@studio_bp.route("/api/studio/fs/list", methods=["GET", "POST"])
@require_auth
def api_fs_list():
    """服务端目录浏览：供「库外单文件」与「添加音乐库」挑选路径。

    本地运行时看到的是本机路径；Docker 部署时默认只在 /app/music 内浏览，
    避免在容器文件系统里乱翻。只读，不带任何写操作。
    """
    from services.scan_service import AUDIO_EXTS

    payload = request.get_json(silent=True) or {}
    raw = (payload.get("path") or request.args.get("path") or "").strip()
    browse_root = _browse_root()

    if browse_root is not None and not raw:
        raw = str(browse_root)

    # 未指定路径：Windows 列出盘符，其他系统从根目录开始
    if not raw:
        if os.name == "nt":
            drives = []
            for letter in "CDEFGHIJKLMNOPQRSTUVWXYZAB":
                drive = f"{letter}:\\"
                if os.path.exists(drive):
                    drives.append({"name": drive, "path": drive})
            return jsonify({"ok": True, "path": "", "parent": None, "dirs": drives, "files": []})
        raw = "/"

    target = Path(raw).expanduser()
    try:
        target = target.resolve()
    except OSError as exc:
        return jsonify({"ok": False, "message": f"路径无法解析：{exc}"}), 400

    clamped = False
    if browse_root is not None:
        try:
            target.relative_to(browse_root)
        except ValueError:
            # 超出允许范围：拉回根目录并告知，而不是直接报错
            target = browse_root
            clamped = True

    if not target.exists() or not target.is_dir():
        return jsonify({"ok": False, "message": "目录不存在"}), 400

    dirs, files = [], []
    try:
        for entry in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith(".") or entry.name.startswith("$"):
                continue
            try:
                if entry.is_dir():
                    dirs.append({"name": entry.name, "path": str(entry)})
                elif entry.suffix.lower() in AUDIO_EXTS:
                    files.append(
                        {
                            "name": entry.name,
                            "path": str(entry),
                            "size": entry.stat().st_size,
                        }
                    )
            except OSError:
                continue
            if len(dirs) + len(files) >= 500:
                break
    except PermissionError:
        return jsonify({"ok": False, "message": "没有权限读取该目录"}), 403

    parent = None
    if target.parent != target:
        if browse_root is None or target != browse_root:
            parent = str(target.parent)

    resp = {"ok": True, "path": str(target), "parent": parent, "dirs": dirs, "files": files}
    if browse_root is not None:
        resp["root"] = str(browse_root)
    if clamped:
        resp["clamped"] = True
        resp["message"] = f"浏览范围限定在 {browse_root}，已回到该目录"
    return jsonify(resp)


@studio_bp.route("/api/studio/external/inspect", methods=["POST"])
@require_auth
def api_external_inspect():
    payload = request.get_json(force=True, silent=True) or {}
    try:
        info = external_file_service.inspect_file(payload.get("path"))
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    info["ok"] = True
    return jsonify(info)


@studio_bp.route("/api/studio/external/run", methods=["POST"])
@require_auth
def api_external_run():
    payload = request.get_json(force=True, silent=True) or {}
    path = str(payload.get("path") or "").strip()
    actions = payload.get("actions") or {}
    actions = {
        key: bool(actions.get(key))
        for key in ("tags", "cover", "lyrics", "save_cover_file")
    }
    # 勾选「保存同目录封面」时必然要先取到封面
    if actions["save_cover_file"]:
        actions["cover"] = True
    if not any(actions.get(k) for k in ("tags", "cover", "lyrics")):
        return jsonify({"ok": False, "message": "请至少选择一项处理内容"}), 400
    try:
        info = external_file_service.inspect_file(path)
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    if job_service.is_type_running("external"):
        return jsonify({"ok": False, "message": "已有单文件任务在运行"}), 409

    settings = _wash_settings(get_studio_settings())
    name = info.get("filename") or Path(path).name
    job = job_service.create_job("external", f"库外文件：{name}", total=1)
    job_service.run_job(
        job,
        lambda job_obj: external_file_service.run_external(
            job_obj, path, actions, settings
        ),
    )
    job_service.cleanup_finished()
    return jsonify({"ok": True, "job": job.snapshot()})

# --------------------------------------------------------------------------
# 曲库目录结构：检测 / 预览 / 整理
# --------------------------------------------------------------------------
@studio_bp.route("/api/studio/cover/structure", methods=["GET"])
@require_auth
def api_cover_structure():
    """目录结构规范性检测：曲目是否直接躺在音乐库根目录（缺专辑父目录）。"""
    from services.cover_policy import cover_mode, structure_report

    settings = get_studio_settings()
    report = structure_report(get_current_library_id())
    report["cover_mode"] = cover_mode(settings)
    report["blocks_cover"] = (report["cover_mode"] == "folder" and not report["ok"])
    return jsonify({"ok": True, "structure": report})


@studio_bp.route("/api/studio/organize/preview", methods=["GET"])
@require_auth
def api_organize_preview():
    """整理预览：将把哪些曲目移动到「歌手/专辑」目录。"""
    from services.organize_service import plan_structure

    plan = plan_structure(get_current_library_id())
    return jsonify({"ok": True, "plan": plan})


@studio_bp.route("/api/studio/organize/run", methods=["POST"])
@require_auth
def api_organize_run():
    """真实移动文件：按标签建「歌手/专辑」目录并归位，同时回填 DB 归属。"""
    from services.organize_service import organize_structure

    if job_service.is_type_running("organize"):
        return jsonify({"ok": False, "message": "已有目录整理任务在运行"}), 409

    library_id = get_current_library_id()
    job = job_service.create_job("organize", "曲库目录结构整理", library_id=library_id)
    job_service.run_job(job, lambda job_obj: organize_structure(library_id, job_obj))
    job_service.cleanup_finished()
    return jsonify({"ok": True, "job": job.snapshot()})


@studio_bp.route("/api/version", methods=["GET"])
@require_auth
def api_version():
    """版本号与构建时间：徽标展示用，镜像里是构建期注入的常量。"""
    from services.version_service import version_info

    return jsonify({"ok": True, **version_info()})
