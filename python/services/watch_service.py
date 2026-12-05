"""
自动监视服务

按刮削中心配置的「监视目录」轮询增量变化：
- 目录内音频文件出现新增或修改（按 mtime/size 判断）时，增量入库（不删记录）；
- 可选自动触发刮削 / 刷洗，统一走后台任务引擎，进度可在「任务」页查看。

实现上刻意不调用 scan_library：完整扫描会做 stale 清理与全库遍历，
不适合「只盯着一个增量目录」的场景，也容易和手动扫描打架。
"""

import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from repository.library_repository import get_current_library_id
from repository.settings_repository import get_studio_settings
from repository.track_repository import add_op_log, commit
from services import job_service
from services.scan_service import (
    AUDIO_EXTS,
    _batch_insert,
    _batch_update,
    _ensure_album_local,
    _ensure_artist_local,
    _normalize_path,
    _process_file,
)
from models.db import get_db

logger = logging.getLogger("tunetree")

_stop_event = threading.Event()
_thread: threading.Thread | None = None
_last_state: dict[str, tuple] = {}
_last_run: dict[str, float] = {}
_last_check: dict[str, float] = {}
_state_lock = threading.Lock()
_wake_event = threading.Event()

POLL_INTERVAL_SECONDS = 20


def start_watcher(app) -> bool:
    """启动自动监视线程（幂等）；返回是否新启动。"""
    global _thread
    if _thread is not None and _thread.is_alive():
        return False

    _stop_event.clear()
    _thread = threading.Thread(
        target=_loop, args=(app,), name="auto-watcher", daemon=True
    )
    _thread.start()
    logger.info("自动监视线程已启动")
    return True


def stop_watcher() -> None:
    _stop_event.set()
    _wake_event.set()


def wake() -> None:
    """保存设置后立即唤醒一次检查。"""
    _wake_event.set()


def _loop(app) -> None:
    while not _stop_event.is_set():
        try:
            with app.app_context():
                tick()
        except Exception as exc:  # noqa: BLE001
            logger.warning("自动监视轮询失败: %s", exc)
        _wake_event.wait(POLL_INTERVAL_SECONDS)
        _wake_event.clear()


def _dir_signature(directory: Path) -> tuple:
    """目录指纹：音频文件数量 + 最新修改时间（增量判断用）。"""
    count = 0
    latest = 0.0
    for dirpath, _dirnames, filenames in os.walk(directory):
        for name in filenames:
            if Path(name).suffix.lower() not in AUDIO_EXTS:
                continue
            try:
                stat = os.stat(os.path.join(dirpath, name))
            except OSError:
                continue
            count += 1
            latest = max(latest, stat.st_mtime)
    return count, round(latest, 3)


def tick(force: bool = False) -> None:
    """检查一轮监视目录。force=True 表示手动「立即检查」，忽略间隔与冷却。"""
    settings = get_studio_settings()
    auto = settings.get("auto", {})
    if not auto.get("enabled") and not force:
        return

    now = time.time()
    cooldown = int(auto.get("cooldown_minutes", 30)) * 60
    interval = max(1, int(auto.get("interval_minutes", 15))) * 60
    library_id = get_current_library_id()

    for entry in auto.get("watch_dirs", []):
        if not entry.get("enabled", True):
            continue
        path = entry.get("path", "")
        if not path:
            continue
        directory = Path(path)
        if not directory.is_dir():
            continue

        with _state_lock:
            previous = _last_state.get(path)
            last_run = _last_run.get(path, 0)
            last_check = _last_check.get(path, 0)
        # 首次见到该目录：只记录基线，不立即触发，避免服务启动就狂扫
        if previous is None:
            with _state_lock:
                _last_state[path] = _dir_signature(directory)
                _last_check[path] = now
            continue
        # 按用户设置的「检查间隔」节流；手动检查不受限制
        if not force and now - last_check < interval:
            continue

        signature = _dir_signature(directory)
        with _state_lock:
            _last_check[path] = now
        if signature == previous:
            continue
        if not force and now - last_run < cooldown:
            continue

        with _state_lock:
            _last_state[path] = signature
            _last_run[path] = now

        _handle_changes(directory, auto, settings, library_id)


def _handle_changes(directory: Path, auto: dict, settings: dict,
                    library_id: int | None) -> None:
    if job_service.is_type_running("watch") or job_service.is_type_running("wash"):
        logger.info("已有刷洗/监视任务在运行，本轮跳过")
        return

    job = job_service.create_job(
        "watch", f"自动监视：{directory.name}", library_id=library_id
    )

    def _worker(job_obj):
        added_ids, changed = _ingest_directory(directory, job_obj, library_id)
        job_obj.log(f"增量入库完成：新增 {len(added_ids)}，更新 {changed}")
        if not added_ids and not changed:
            job_obj.set_message("目录有变化，但没有新增曲目")
            return {"message": job_obj.message}

        on_new = auto.get("on_new_file", {})
        actions = {}
        if on_new.get("scrape"):
            actions.update({"cover_missing": True, "lyrics": True})
        if not actions or not added_ids:
            job_obj.set_message("已入库，未开启自动刮削")
            return {"message": job_obj.message}

        # 复用刷洗引擎处理本轮新入库的曲目
        from services.wash_service import run_wash

        job_obj.set_message("正在自动刷洗新入库曲目…")
        result = run_wash(
            job_obj,
            {"mode": "tracks", "track_ids": added_ids},
            actions,
            settings,
            library_id=library_id,
        )
        return result

    job_service.run_job(job, _worker)


def _ingest_directory(directory: Path, job, library_id: int | None):
    """把目录中新增/修改的音频文件增量写入曲库，返回 (新增 id 列表, 更新数)。"""
    db = get_db()
    if library_id is not None:
        rows = db.execute(
            "SELECT path, id, mtime, size FROM tracks WHERE library_id=?",
            (library_id,),
        ).fetchall()
    else:
        rows = db.execute("SELECT path, id, mtime, size FROM tracks").fetchall()
    existing = {
        _normalize_path(row["path"]): {
            "id": row["id"],
            "mtime": row["mtime"],
            "size": row["size"],
            "original_path": row["path"],
        }
        for row in rows
    }

    scanned_at = time.time()
    pending_inserts, pending_updates = [], []
    artist_cache: dict[str, int] = {}
    album_cache: dict[tuple, int] = {}
    added_ids: list[int] = []
    updated = 0

    files = []
    for dirpath, _dirnames, filenames in os.walk(directory):
        for name in filenames:
            if Path(name).suffix.lower() in AUDIO_EXTS:
                files.append(Path(dirpath) / name)

    job.set_total(len(files))
    for filepath in files:
        if job.cancel_event.is_set():
            break
        try:
            result = _process_file(filepath, existing, scanned_at, str(directory))
        except Exception as exc:  # noqa: BLE001
            job.bump("processed")
            job.log(f"解析失败 {filepath.name}: {exc}", level="error")
            continue
        job.bump("processed")
        if not result or result[0] == "skip":
            continue

        if result[0] == "update":
            _op, data, existing_id, meta_info = result
        else:
            _op, data, meta_info = result
            existing_id = None

        artist_name = meta_info["artist_name"] if meta_info else ""
        album_name = meta_info["album_name"] if meta_info else ""
        album_artist_name = meta_info["album_artist_name"] if meta_info else ""
        track_artist_name = meta_info["track_artist_name"] if meta_info else ""
        year = meta_info["year"] if meta_info else None

        artist_id = album_id = None
        effective_artist = album_artist_name or artist_name
        if effective_artist:
            if effective_artist not in artist_cache:
                artist_cache[effective_artist] = _ensure_artist_local(
                    db, effective_artist, library_id=library_id
                )
            artist_id = artist_cache[effective_artist]
            if album_name:
                key = (artist_id, album_name)
                if key not in album_cache:
                    album_cache[key] = _ensure_album_local(
                        db, album_name, artist_id, year=year, library_id=library_id
                    )
                album_id = album_cache[key]

        extended = data + (artist_id, album_id, track_artist_name, library_id)

        if existing_id is None:
            pending_inserts.append(extended)
        else:
            pending_updates.append(extended + (existing_id,))
            updated += 1

        if len(pending_inserts) >= 50 or len(pending_updates) >= 50:
            _flush(pending_inserts, pending_updates, added_ids)
            pending_inserts.clear()
            pending_updates.clear()

    _flush(pending_inserts, pending_updates, added_ids)
    commit()

    if added_ids or updated:
        add_op_log(
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "watch",
            f"监视目录「{directory}」增量入库：新增 {len(added_ids)}，更新 {updated}",
            library_id=library_id,
        )
        commit()
    return added_ids, updated


def _flush(inserts, updates, added_ids):
    db = get_db()
    if inserts:
        _batch_insert(db, inserts)
    if updates:
        _batch_update(db, updates)
    db.commit()
    # 取回刚插入的 id，供自动刷洗使用
    for data in inserts:
        row = db.execute(
            "SELECT id FROM tracks WHERE path=?", (data[0],)
        ).fetchone()
        if row:
            added_ids.append(row["id"])