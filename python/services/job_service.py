"""
后台任务引擎

「刮削中心 / 刷洗元数据 / 自动监视」产生的耗时操作统一走这里：
- 每个任务一个后台线程（同一时刻同类任务互斥，见 can_start）
- 内存中维护实时进度，供前端 1 秒轮询
- 结束时把摘要写入 job_runs 表，供「任务进度和日志」页回看
"""

import json
import logging
import threading
import time
import uuid
from datetime import datetime

from models.db import get_db_background

logger = logging.getLogger("tunetree")

MAX_JOB_LOGS = 400

_jobs = {}
_jobs_lock = threading.Lock()


class Job:
    """一次后台任务的运行时状态（线程安全由 _lock 保证）。"""

    def __init__(self, job_type: str, title: str, total: int = 0,
                 library_id: int | None = None):
        self.id = uuid.uuid4().hex[:12]
        self.type = job_type
        self.title = title
        self.status = "running"
        self.total = int(total or 0)
        self.processed = 0
        self.succeeded = 0
        self.failed = 0
        self.skipped = 0
        self.bytes_saved = 0
        self.message = "任务已启动"
        self.created_at = time.time()
        self.started_at = self.created_at
        self.finished_at = None
        self.library_id = library_id
        self.cancel_event = threading.Event()
        self.logs = []
        self.detail = {}
        self._lock = threading.Lock()

    # ---------- 状态更新 ----------
    def log(self, text: str, level: str = "info") -> None:
        with self._lock:
            self.logs.append(
                {
                    "ts": datetime.now().strftime("%H:%M:%S"),
                    "level": level,
                    "text": text,
                }
            )
            if len(self.logs) > MAX_JOB_LOGS:
                self.logs = self.logs[-MAX_JOB_LOGS:]

    def bump(self, field: str, amount: int = 1) -> None:
        with self._lock:
            setattr(self, field, getattr(self, field) + amount)

    def set_total(self, total: int) -> None:
        with self._lock:
            self.total = max(0, int(total))

    def set_message(self, message: str) -> None:
        with self._lock:
            self.message = str(message)

    def snapshot(self) -> dict:
        with self._lock:
            now = time.time()
            elapsed = (self.finished_at or now) - self.started_at
            percent = 0.0
            if self.total > 0:
                percent = min(100.0, self.processed * 100.0 / self.total)
            elif self.status != "running":
                percent = 100.0
            return {
                "id": self.id,
                "type": self.type,
                "title": self.title,
                "status": self.status,
                "total": self.total,
                "processed": self.processed,
                "succeeded": self.succeeded,
                "failed": self.failed,
                "skipped": self.skipped,
                "bytes_saved": self.bytes_saved,
                "percent": round(percent, 1),
                "message": self.message,
                "elapsed_seconds": int(elapsed),
                "created_at": self.created_at,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "cancel_requested": self.cancel_event.is_set(),
                "detail": self.detail,
                "logs": list(self.logs),
            }


def _persist_job(job: Job) -> None:
    """把任务摘要写入 job_runs（后台线程，失败不影响主流程）。"""
    try:
        db = get_db_background()
        db.execute(
            "INSERT INTO job_runs (job_id, job_type, title, status, total, processed,"
            " succeeded, failed, skipped, bytes_saved, message, detail, created_at,"
            " finished_at, library_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                job.id,
                job.type,
                job.title,
                job.status,
                job.total,
                job.processed,
                job.succeeded,
                job.failed,
                job.skipped,
                job.bytes_saved,
                job.message,
                json.dumps(job.detail, ensure_ascii=False)[:4000],
                job.created_at,
                job.finished_at,
                job.library_id,
            ),
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("任务记录写入失败: %s", exc)


def create_job(job_type: str, title: str, total: int = 0,
               library_id: int | None = None) -> Job:
    job = Job(job_type, title, total=total, library_id=library_id)
    with _jobs_lock:
        _jobs[job.id] = job
    return job


def run_job(job: Job, worker) -> Job:
    """在后台线程中执行 worker(job)，worker 返回 dict 作为 detail。

    worker 内部需自行捕获可预期的异常；这里只兜底未捕获异常。
    任务必须运行在 Flask 应用上下文中（数据库连接依赖 g）。
    """

    def _runner():
        from services.task_service import get_app

        flask_app = get_app()
        try:
            if flask_app is not None:
                with flask_app.app_context():
                    result = worker(job) or {}
            else:
                result = worker(job) or {}
            with job._lock:
                if job.cancel_event.is_set():
                    job.status = "cancelled"
                    job.message = job.message or "任务已取消"
                else:
                    job.status = "success"
                job.detail = result if isinstance(result, dict) else {}
                if not job.detail.get("message") and job.message:
                    job.detail["message"] = job.message
        except Exception as exc:  # noqa: BLE001
            logger.exception("后台任务执行失败: %s", exc)
            with job._lock:
                job.status = "failed"
                job.message = f"任务失败：{exc}"
                job.detail = {"message": job.message}
            job.log(f"任务失败：{exc}", level="error")
        finally:
            with job._lock:
                job.finished_at = time.time()
                if job.status == "running":
                    job.status = "success"
            _persist_job(job)

    thread = threading.Thread(target=_runner, name=f"job-{job.type}", daemon=True)
    thread.start()
    return job


def get_job(job_id: str) -> Job | None:
    with _jobs_lock:
        return _jobs.get(job_id)


def cancel_job(job_id: str) -> bool:
    job = get_job(job_id)
    if not job:
        return False
    job.cancel_event.set()
    job.log("已请求取消，正在安全退出…", level="warn")
    job.set_message("正在取消…")
    return True


def is_type_running(job_type: str) -> bool:
    with _jobs_lock:
        return any(
            job.type == job_type and job.status == "running"
            for job in _jobs.values()
        )


def list_running() -> list[dict]:
    with _jobs_lock:
        jobs = [job for job in _jobs.values() if job.status == "running"]
    return [job.snapshot() for job in jobs]


def cleanup_finished(max_keep: int = 30) -> None:
    """内存中只保留最近若干个已结束任务，避免长时间运行后占用过大。"""
    with _jobs_lock:
        finished = sorted(
            (job for job in _jobs.values() if job.status != "running"),
            key=lambda j: j.finished_at or j.created_at,
        )
        for job in finished[:-max_keep]:
            _jobs.pop(job.id, None)


def list_history(limit: int = 50, job_type: str | None = None,
                 library_id: int | None = None) -> list[dict]:
    db = get_db_background()
    sql = (
        "SELECT id, job_id, job_type, title, status, total, processed, succeeded,"
        " failed, skipped, bytes_saved, message, detail, created_at, finished_at"
        " FROM job_runs"
    )
    clauses, params = [], []
    if job_type:
        clauses.append("job_type=?")
        params.append(job_type)
    if library_id is not None:
        clauses.append("(library_id=? OR library_id IS NULL)")
        params.append(library_id)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(int(limit))
    rows = db.execute(sql, params).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        raw = item.get("detail")
        if isinstance(raw, str) and raw:
            try:
                item["detail"] = json.loads(raw)
            except ValueError:
                item["detail"] = {}
        else:
            item["detail"] = raw or {}
        items.append(item)
    return items


def mark_stale_jobs() -> None:
    """进程重启后，把上次残留的 running 记录标记为中断。"""
    try:
        db = get_db_background()
        db.execute(
            "UPDATE job_runs SET status='interrupted', message=COALESCE(message,'') ||"
            " '（服务重启，任务中断）', finished_at=? WHERE status='running'",
            (time.time(),),
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("清理残留任务记录失败: %s", exc)