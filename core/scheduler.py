"""配置文件访问与后台定时检查管理器。"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from PySide6.QtCore import QObject, Signal


LOGGER = logging.getLogger(__name__)


class JsonSettings:
    """Small JSON settings store with safe defaults and atomic replacement."""

    DEFAULTS: dict[str, Any] = {
        "theme": "light",
        "export_dir": "exports",
        "auto_collect": False,
        "auto_collect_time": "09:00",
        "samples_seeded": False,
        "morning_edition_seeded": False,
        "sidebar_visible": True,
    }

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self._lock = threading.RLock()
        self._data = dict(self.DEFAULTS)
        self.load()

    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                self.save()
                return
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._data = {**self.DEFAULTS, **loaded}
            except (OSError, json.JSONDecodeError):
                LOGGER.warning("Settings file was unreadable; defaults will be used", exc_info=True)
                self._data = dict(self.DEFAULTS)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, self.DEFAULTS.get(key, default))

    def set(self, key: str, value: Any, persist: bool = True) -> None:
        with self._lock:
            self._data[key] = value
            if persist:
                self.save()

    def update(self, values: dict[str, Any], persist: bool = True) -> None:
        with self._lock:
            self._data.update(values)
            if persist:
                self.save()

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            temporary.replace(self.path)


class SourceStore:
    """Read and write the list shown in “管理常看网站”."""

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self._lock = threading.RLock()

    def load(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                self.save([])
                return []
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                raw_sources = payload.get("sources", []) if isinstance(payload, dict) else payload
                if not isinstance(raw_sources, list):
                    return []
                cleaned: list[dict[str, Any]] = []
                for item in raw_sources:
                    if not isinstance(item, dict):
                        continue
                    url = str(item.get("url") or "").strip()
                    if not url:
                        continue
                    cleaned.append(
                        {
                            "name": str(item.get("name") or "").strip() or "常看网站",
                            "url": url,
                            "category": str(item.get("category") or "脑力热身").strip()
                            or "脑力热身",
                            "enabled": bool(item.get("enabled", True)),
                        }
                    )
                return cleaned
            except (OSError, json.JSONDecodeError, TypeError):
                LOGGER.warning("Sources file was unreadable", exc_info=True)
                return []

    def save(self, sources: list[dict[str, Any]]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "sources": [
                    {
                        "name": str(source.get("name") or "常看网站").strip(),
                        "url": str(source.get("url") or "").strip(),
                        "category": str(source.get("category") or "脑力热身").strip()
                        or "脑力热身",
                        "enabled": bool(source.get("enabled", True)),
                    }
                    for source in sources
                    if str(source.get("url") or "").strip()
                ],
            }
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            temporary.replace(self.path)


class CollectionScheduler(QObject):
    """APScheduler wrapper. It never touches widgets from its worker thread."""

    run_requested = Signal(str)
    JOB_ID = "daily-knowledge-collection"

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
        self._started = False

    @property
    def is_running(self) -> bool:
        if not self._started:
            return False
        job = self._scheduler.get_job(self.JOB_ID)
        return bool(job and job.next_run_time)

    def next_run_time(self) -> datetime | None:
        if not self._started:
            return None
        job = self._scheduler.get_job(self.JOB_ID)
        return getattr(job, "next_run_time", None) if job else None

    def start(self) -> None:
        if not self._started:
            self._scheduler.start()
            self._started = True

    def start_daily(self, hour: int = 9, minute: int = 0) -> None:
        self.start()
        trigger = CronTrigger(hour=int(hour) % 24, minute=int(minute) % 60, timezone="Asia/Shanghai")
        self._scheduler.add_job(
            self._emit_run_request,
            trigger=trigger,
            id=self.JOB_ID,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )

    def start_interval(self, minutes: int = 60) -> None:
        """Available for callers that prefer a more frequent collection cadence."""

        self.start()
        trigger = IntervalTrigger(minutes=max(1, int(minutes)), next_run_time=datetime.now() + timedelta(minutes=minutes))
        self._scheduler.add_job(
            self._emit_run_request,
            trigger=trigger,
            id=self.JOB_ID,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )

    def pause(self) -> None:
        if self._started and self._scheduler.get_job(self.JOB_ID):
            self._scheduler.remove_job(self.JOB_ID)

    def trigger_now(self) -> None:
        self._emit_run_request("manual")

    def _emit_run_request(self, reason: str = "schedule") -> None:
        self.run_requested.emit(reason)

    def shutdown(self) -> None:
        if self._started:
            self._scheduler.shutdown(wait=False)
            self._started = False
