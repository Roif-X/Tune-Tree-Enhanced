"""刷洗结果队列（跳过 / 异常）的单元测试：任务详情要带上曲目 id 供前端建队列。"""

import threading

import services.wash_service as ws


class FakeJob:
    def __init__(self):
        self.cancel_event = threading.Event()
        self.detail = {}
        self.skipped = 0
        self.succeeded = 0
        self.failed = 0
        self.processed = 0
        self.bytes_saved = 0
        self.total = 0
        self.logs = []
        self.message = ""

    def bump(self, key):
        setattr(self, key, getattr(self, key) + 1)

    def log(self, text, level="info"):
        self.logs.append((level, text))

    def set_total(self, total):
        self.total = total

    def set_message(self, message):
        self.message = message


def _prepare(monkeypatch, process):
    tracks = [
        {"id": 1, "filename": "a.mp3", "title": "A", "album": "X", "album_id": None,
         "artist": "AA", "path": "/tmp/a.mp3", "pending": 0, "has_lyrics": 0},
        {"id": 2, "filename": "b.mp3", "title": "B", "album": "X", "album_id": None,
         "artist": "BB", "path": "/tmp/b.mp3", "pending": 0, "has_lyrics": 0},
    ]
    monkeypatch.setattr(ws, "_library_id_or_current", lambda value: 1)
    monkeypatch.setattr(ws, "resolve_scope", lambda scope, library_id: ([], tracks))
    monkeypatch.setattr(ws, "get_library_root", lambda: None)
    monkeypatch.setattr(ws, "cover_blocked", lambda settings, library_id: None)
    monkeypatch.setattr(
        ws, "measure_tracks_bytes",
        lambda items: {"bytes": 0, "files": 0, "missing": 0, "seconds": 0.0},
    )
    monkeypatch.setattr(ws, "process_track_metadata", process)
    monkeypatch.setattr(ws, "commit", lambda: None)
    monkeypatch.setattr(ws, "add_op_log", lambda *args, **kwargs: None)
    return tracks


def test_skipped_failed_tracks_can_be_sqlite_rows(monkeypatch):
    """tracks 来自 sqlite3.Row 时没有 .get；结果队列仍要能记录跳过/失败，不能把任务带崩。"""

    class RowTrack:
        def __init__(self, data):
            self._data = data

        def __getitem__(self, key):
            return self._data[key]

    tracks = [
        RowTrack({"id": 1, "filename": "a.mp3", "title": "A", "album": "X",
                 "album_id": None, "artist": "AA", "path": "/tmp/a.mp3",
                 "pending": 0, "has_lyrics": 0}),
        RowTrack({"id": 2, "filename": "b.mp3", "title": "B", "album": "X",
                 "album_id": None, "artist": "BB", "path": "/tmp/b.mp3",
                 "pending": 0, "has_lyrics": 0}),
    ]

    monkeypatch.setattr(ws, "_library_id_or_current", lambda value: 1)
    monkeypatch.setattr(ws, "resolve_scope", lambda scope, library_id: ([], tracks))
    monkeypatch.setattr(ws, "get_library_root", lambda: None)
    monkeypatch.setattr(ws, "cover_blocked", lambda settings, library_id: None)
    monkeypatch.setattr(
        ws, "measure_tracks_bytes",
        lambda items: {"bytes": 0, "files": 0, "missing": 0, "seconds": 0.0},
    )
    monkeypatch.setattr(
        ws, "process_track_metadata",
        lambda track, actions, settings: (
            {"changed": False, "message": "跳过"} if track["id"] == 1
            else {"error": "写入失败"}
        ),
    )
    monkeypatch.setattr(ws, "commit", lambda: None)
    monkeypatch.setattr(ws, "add_op_log", lambda *args, **kwargs: None)

    job = FakeJob()
    detail = ws.run_wash(
        job,
        {"mode": "all"},
        {"tags": True, "lyrics": True},
        {"lyrics": {"overwrite": False, "fill_missing": True}, "cover": {}},
        None,
    )

    assert job.skipped == 1 and job.failed == 1
    assert detail["skipped_tracks"][0]["filename"] == "a.mp3"
    assert detail["failed_tracks"][0]["filename"] == "b.mp3"


def test_skipped_and_failed_tracks_are_reported(monkeypatch):
    def process(track, actions, settings):
        if track["id"] == 1:
            return {"changed": False, "message": "标签已是最新"}
        return {"error": "写入失败：权限不足"}

    _prepare(monkeypatch, process)
    job = FakeJob()
    detail = ws.run_wash(
        job,
        {"mode": "all"},
        {"tags": True, "lyrics": True},
        {"lyrics": {"overwrite": False, "fill_missing": True}, "cover": {}},
        None,
    )
    assert job.skipped == 1 and job.failed == 1
    assert [item["id"] for item in detail["skipped_tracks"]] == [1]
    assert [item["id"] for item in detail["failed_tracks"]] == [2]
    assert "标签已是最新" in detail["skipped_tracks"][0]["reason"]
    assert "权限不足" in detail["failed_tracks"][0]["reason"]
