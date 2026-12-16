"""KnowledgeHarvest 启动入口。"""

from __future__ import annotations

import logging
import sys
import traceback
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from core.compound_engine import CompoundEngine  # noqa: E402
from core.database import Database  # noqa: E402
from core.fetcher import Fetcher  # noqa: E402
from core.scheduler import JsonSettings, SourceStore  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


LOGGER = logging.getLogger("knowledgeharvest")
_ERROR_DIALOG_OPEN = False


def _configure_logging(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = data_dir / "knowledgeharvest.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


def _install_friendly_exception_hook() -> None:
    """Log technical details locally and show only a calm Chinese message."""

    def handle_exception(exc_type, exc_value, exc_traceback) -> None:
        global _ERROR_DIALOG_OPEN
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        LOGGER.critical(
            "Unhandled error:\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_traceback)),
        )
        app = QApplication.instance()
        if app is None or _ERROR_DIALOG_OPEN:
            return
        _ERROR_DIALOG_OPEN = True

        def show_message() -> None:
            global _ERROR_DIALOG_OPEN
            try:
                active = app.activeWindow()
                QMessageBox.warning(
                    active,
                    "出了点小状况",
                    "刚才的操作没有完成。你的知识库不会受影响。\n\n"
                    "可以重新试一次刚才的操作；如果仍然不行，请关闭软件后重新打开。",
                )
            finally:
                _ERROR_DIALOG_OPEN = False

        QTimer.singleShot(0, show_message)

    sys.excepthook = handle_exception


def _seed_first_launch_content(database: Database, settings: JsonSettings) -> None:
    try:
        if not bool(settings.get("samples_seeded", False)):
            database.seed_samples()
            settings.set("samples_seeded", True)
        if not bool(settings.get("morning_edition_seeded", False)):
            database.seed_morning_edition()
            settings.set("morning_edition_seeded", True)
    except Exception:
        LOGGER.exception("Could not seed the initial articles")


def main() -> int:
    data_dir = ROOT_DIR / "data"
    _configure_logging(data_dir)

    app = QApplication(sys.argv)
    app.setApplicationName("KnowledgeHarvest")
    app.setApplicationDisplayName("KnowledgeHarvest · 知识收获")
    app.setOrganizationName("KnowledgeHarvest")
    _install_friendly_exception_hook()

    (ROOT_DIR / "exports").mkdir(parents=True, exist_ok=True)
    settings = JsonSettings(ROOT_DIR / "config" / "settings.json")
    sources = SourceStore(ROOT_DIR / "config" / "sources.json")
    database = Database(data_dir / "knowledgeharvest.db")
    _seed_first_launch_content(database, settings)

    engine = CompoundEngine(database)
    fetcher = Fetcher()
    window = MainWindow(
        database=database,
        engine=engine,
        fetcher=fetcher,
        settings=settings,
        sources=sources,
        root_dir=ROOT_DIR,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
