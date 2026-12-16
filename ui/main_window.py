"""KnowledgeHarvest 主窗口：菜单、顶部收藏栏与三栏阅读工作区。"""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QByteArray,
    QObject,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QColor, QCloseEvent, QFont, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
    PushButton,
    Theme,
    setTheme,
    setThemeColor,
)

from core.briefing_engine import BriefingEngine
from core.compound_engine import CompoundEngine, RelatedArticle
from core.database import Database, estimate_reading_minutes
from core.fetcher import FeedBatch, Fetcher, FetchResult, FriendlyFetchError
from core.scheduler import CollectionScheduler, JsonSettings, SourceStore
from ui.theme import build_main_stylesheet, format_minutes, get_palette, quote_for_today
from ui.widgets.guide_dialog import GuideDialog, ReviewDialog
from ui.widgets.manual_dialog import ManualPasteDialog
from ui.widgets.search_modal import SearchModal
from ui.widgets.source_dialog import SourceDialog


LOGGER = logging.getLogger(__name__)


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _shorten(text: str, length: int) -> str:
    value = re.sub(r"\s+", " ", text or "").strip()
    return value if len(value) <= length else value[: length - 1].rstrip() + "…"


def _friendly_date(value: str) -> str:
    if not value:
        return "日期未注明"
    date_part = value[:10]
    today = datetime.now().astimezone().date().isoformat()
    if date_part == today:
        return "今天"
    return date_part


def _format_collected(value: str) -> str:
    if not value:
        return "刚刚收藏"
    try:
        moment = datetime.fromisoformat(value)
        today = datetime.now().astimezone().date()
        if moment.date() == today:
            return f"今天 {moment.strftime('%H:%M')}"
        if moment.year == today.year:
            return moment.strftime("%m月%d日")
        return moment.strftime("%Y年%m月%d日")
    except ValueError:
        return value[:10]


def _content_to_html(content: str, dark: bool = False) -> str:
    """Turn plain or lightly marked text into comfortable rich-text paragraphs."""

    p = get_palette(dark)
    lines = (content or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    parts: list[str] = []
    list_tag: str | None = None
    paragraph: list[str] = []

    def close_list() -> None:
        nonlocal list_tag
        if list_tag:
            parts.append(f"</{list_tag}>")
            list_tag = None

    def flush_paragraph() -> None:
        if paragraph:
            joined = "<br>".join(html.escape(item) for item in paragraph)
            parts.append(
                f'<p style="margin: 0 0 17px 0; line-height: 185%; '
                f'font-family: Georgia, \'Microsoft YaHei UI\', \'KaiTi\'; font-size: 16px;">{joined}</p>'
            )
            paragraph.clear()

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            flush_paragraph()
            close_list()
            continue
        heading = re.match(r"^(#{1,4})\s+(.+)$", line)
        if heading:
            flush_paragraph()
            close_list()
            level = min(4, len(heading.group(1)) + 1)
            parts.append(
                f'<h{level} style="margin: 22px 0 10px 0; line-height: 140%;">'
                f"{html.escape(heading.group(2))}</h{level}>"
            )
            continue
        quote = re.match(r"^>\s?(.+)$", line)
        if quote:
            flush_paragraph()
            close_list()
            parts.append(
                f'<blockquote style="margin: 16px 0; padding: 10px 16px; color: {p.muted}; '
                f'border-left: 3px solid {p.accent}; background-color: {p.surface};">'
                f"{html.escape(quote.group(1))}</blockquote>"
            )
            continue
        bullet = re.match(r"^[-*•]\s+(.+)$", line)
        if bullet:
            flush_paragraph()
            if list_tag != "ul":
                close_list()
                list_tag = "ul"
                parts.append('<ul style="margin: 6px 0 15px 22px;">')
            parts.append(
                f'<li style="margin: 0 0 8px 0; line-height: 180%;">{html.escape(bullet.group(1))}</li>'
            )
            continue
        numbered = re.match(r"^\d+[.、]\s+(.+)$", line)
        if numbered:
            flush_paragraph()
            if list_tag != "ol":
                close_list()
                list_tag = "ol"
                parts.append('<ol style="margin: 6px 0 15px 24px;">')
            parts.append(
                f'<li style="margin: 0 0 8px 0; line-height: 180%;">{html.escape(numbered.group(1))}</li>'
            )
            continue
        close_list()
        paragraph.append(line)
    flush_paragraph()
    close_list()
    return "".join(parts) or "<p>（这篇收藏暂时没有正文）</p>"


# ----------------------------------------------------------------------
# Background workers
# ----------------------------------------------------------------------
class _FetchSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class _FetchWorker(QRunnable):
    def __init__(self, fetcher: Fetcher, link: str):
        super().__init__()
        self.fetcher = fetcher
        self.link = link
        self.signals = _FetchSignals()

    @Slot()
    def run(self) -> None:
        try:
            result = self.fetcher.fetch(self.link)
            self.signals.finished.emit(result)
        except FriendlyFetchError as error:
            self.signals.failed.emit(error.user_message)
        except Exception:
            LOGGER.exception("Unexpected error while collecting %s", self.link)
            self.signals.failed.emit(
                "刚才没能完成收藏，可能是这个网页比较特殊。请稍后再试，或换一个链接。"
            )


class _FeedSignals(QObject):
    finished = Signal(object)


class _FeedCheckWorker(QRunnable):
    def __init__(
        self,
        fetcher: Fetcher,
        sources: list[dict[str, Any]],
        known_links: set[str],
    ):
        super().__init__()
        self.fetcher = fetcher
        self.sources = list(sources)
        self.known_links = set(known_links)
        self.signals = _FeedSignals()

    @Slot()
    def run(self) -> None:
        batches: list[FeedBatch] = []
        for source in self.sources:
            try:
                batch = self.fetcher.fetch_feed(
                    source.get("url", ""),
                    source_name=source.get("name", ""),
                    known_links=self.known_links,
                    limit=2,
                    category=source.get("category", ""),
                )
            except Exception:
                LOGGER.exception("Unexpected feed error for %s", source.get("url"))
                batch = FeedBatch(
                    source.get("name") or "常看网站",
                    [],
                    "暂时无法读取更新",
                    source.get("category", ""),
                )
            batches.append(batch)
            self.known_links.update(result.url for result in batch.results)
        self.signals.finished.emit(batches)


# ----------------------------------------------------------------------
# Small presentation widgets
# ----------------------------------------------------------------------
class _NavButton(QFrame):
    clicked = Signal(str)

    def __init__(
        self,
        key: str,
        glyph: str,
        text: str,
        count: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.key = key
        self.setObjectName("NavButton")
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(40)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 10, 0)
        layout.setSpacing(10)
        self.glyph_label = QLabel(glyph)
        self.glyph_label.setObjectName("NavGlyph")
        self.glyph_label.setFixedWidth(18)
        self.glyph_label.setAlignment(Qt.AlignCenter)
        self.text_label = QLabel(text)
        self.text_label.setObjectName("NavText")
        self.count_label = QLabel(count)
        self.count_label.setObjectName("NavCount")
        self.count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.glyph_label)
        layout.addWidget(self.text_label, 1)
        layout.addWidget(self.count_label)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        _repolish(self)

    def set_count(self, value: Any) -> None:
        self.count_label.setText(str(value))

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(event)


class _MorningEntry(QFrame):
    clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("MorningEntry")
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(64)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(11, 9, 10, 9)
        layout.setSpacing(9)
        glyph = QLabel("☀")
        glyph.setObjectName("MorningEntryGlyph")
        glyph.setAlignment(Qt.AlignCenter)
        glyph.setFixedSize(34, 34)
        layout.addWidget(glyph)
        text_box = QVBoxLayout()
        text_box.setSpacing(1)
        title = QLabel("今日晨间 30 分钟清单")
        title.setObjectName("MorningEntryTitle")
        title.setTextFormat(Qt.PlainText)
        self.summary_label = QLabel("4 篇 · 约 30 分钟")
        self.summary_label.setObjectName("MorningEntrySummary")
        self.summary_label.setTextFormat(Qt.PlainText)
        text_box.addWidget(title)
        text_box.addWidget(self.summary_label)
        layout.addLayout(text_box, 1)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        _repolish(self)

    def set_summary(self, count: int, planned_minutes: float, energy_minutes: float) -> None:
        if float(energy_minutes) >= 30.0:
            text = f"今日圆满完成 · {format_minutes(energy_minutes)}/30"
        elif count:
            text = f"今日精选 {count} 篇 · {format_minutes(energy_minutes)}/30"
        else:
            text = "今天暂无新精选 · 慢慢来"
        self.summary_label.setText(text)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit("morning")
        super().mouseReleaseEvent(event)


class _ArticleCard(QFrame):
    clicked = Signal(int)

    def __init__(self, article: dict[str, Any], parent: QWidget | None = None):
        super().__init__(parent)
        self.article_id = int(article["id"])
        self.setObjectName("ArticleCard")
        self.setProperty("selected", False)
        self.setProperty("done", bool(article.get("_morning_done")))
        self.setProperty("unread", not bool(article.get("is_read")))
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 13)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel(article.get("title") or "未命名文章")
        title.setObjectName("CardTitle")
        title.setProperty("read", bool(article.get("is_read")))
        title.setWordWrap(True)
        title.setTextFormat(Qt.PlainText)
        title.setMaximumHeight(49)
        top.addWidget(title, 1)
        if article.get("is_starred"):
            star = QLabel("★")
            star.setObjectName("CardStar")
            star.setToolTip("重点收藏")
            top.addWidget(star, 0, Qt.AlignTop)
        layout.addLayout(top)

        if article.get("role"):
            role_row = QHBoxLayout()
            role_row.setSpacing(6)
            role = QLabel(
                f"☀ {article.get('role')} · 约 {format_minutes(float(article.get('planned_minutes') or 0))} 分钟"
            )
            role.setObjectName("CardRole")
            role.setTextFormat(Qt.PlainText)
            role_row.addWidget(role)
            if article.get("_morning_done"):
                done = QLabel("✓ 已吸收")
                done.setObjectName("CardDone")
                role_row.addWidget(done)
            role_row.addStretch(1)
            layout.addLayout(role_row)

        meta = QHBoxLayout()
        meta.setSpacing(7)
        source = QLabel(_shorten(article.get("source") or "未注明来源", 18))
        source.setObjectName("CardMeta")
        source.setTextFormat(Qt.PlainText)
        date = QLabel(f"·  {_format_collected(article.get('collected_at') or '')}")
        date.setObjectName("CardMeta")
        meta.addWidget(source)
        meta.addWidget(date)
        meta.addStretch(1)
        for tag in (article.get("tags") or [])[:1]:
            chip = QLabel(f"# {_shorten(tag, 9)}")
            chip.setObjectName("CardTag")
            meta.addWidget(chip)
        layout.addLayout(meta)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        _repolish(self)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.article_id)
        super().mouseReleaseEvent(event)


class _RelatedCard(QFrame):
    clicked = Signal(int)

    def __init__(self, item: RelatedArticle, parent: QWidget | None = None):
        super().__init__(parent)
        self.article_id = int(item.article["id"])
        self.setObjectName("RelatedCard")
        self.setCursor(Qt.PointingHandCursor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(2)
        self.setMinimumHeight(54)
        title = QLabel(_shorten(item.article.get("title") or "未命名文章", 20))
        title.setObjectName("RelatedTitle")
        title.setTextFormat(Qt.PlainText)
        shared_text = "、".join(item.shared_keywords[:3]) if item.shared_keywords else "内容话题相近"
        source_name = _shorten(item.article.get("source") or "旧收藏", 9)
        subtitle = QLabel(f"{source_name} · {shared_text}")
        subtitle.setObjectName("RelatedMeta")
        subtitle.setTextFormat(Qt.PlainText)
        layout.addWidget(title)
        layout.addWidget(subtitle)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.article_id)
        super().mouseReleaseEvent(event)


class _CenteredArticleWrap(QWidget):
    """Keep the reading column at or below 760 px while centering it in wide panes."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ArticleWrap")
        self._layout = QHBoxLayout(self)
        self._layout.setSpacing(0)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.article_view = QTextBrowser(self)
        self.article_view.setObjectName("ArticleView")
        self.article_view.setFrameShape(QFrame.NoFrame)
        self.article_view.setOpenExternalLinks(False)
        self.article_view.setOpenLinks(False)
        self.article_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.article_view.setMinimumHeight(210)
        self._layout.addWidget(self.article_view)

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        side = max(0, (event.size().width() - 760) // 2)
        self._layout.setContentsMargins(side, 0, side, 0)
        super().resizeEvent(event)


class MainWindow(QMainWindow):
    """The three-pane desktop workspace."""

    def __init__(
        self,
        database: Database,
        engine: CompoundEngine,
        fetcher: Fetcher,
        settings: JsonSettings,
        sources: SourceStore,
        root_dir: str | Path,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.db = database
        self.engine = engine
        self.fetcher = fetcher
        self.settings = settings
        self.sources = sources
        self.root_dir = Path(root_dir).resolve()
        self.briefing = BriefingEngine(self.db)
        self.dark = str(settings.get("theme", "light")).lower() == "dark"
        setTheme(Theme.DARK if self.dark else Theme.LIGHT)
        setThemeColor(get_palette(self.dark).accent, save=False)

        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(5)
        self.scheduler = CollectionScheduler(self)
        self.scheduler.run_requested.connect(self._on_scheduler_request)

        self.current_article: dict[str, Any] | None = None
        self.selected_id: int | None = None
        self.active_category = "all"
        self.active_tag: str | None = None
        self.quick_mode = "latest"
        self.review_article_id: int | None = None
        self.current_rows: list[dict[str, Any]] = []
        self.morning_plan: list[dict[str, Any]] = []
        self.morning_energy_minutes = self.db.daily_energy_minutes()
        self.morning_energy_ids = self.db.daily_energy_article_ids()
        self._energy_celebrated = self.morning_energy_minutes >= 30.0
        self.cards_by_id: dict[int, _ArticleCard] = {}
        self.nav_buttons: dict[str, _NavButton] = {}
        self.tag_buttons: dict[str, _NavButton] = {}
        self.quick_buttons: dict[str, QPushButton] = {}
        self.morning_entry: _MorningEntry | None = None
        self.related_cards: list[QWidget] = []
        self._loading_notes = False
        self._note_dirty = False
        self._fetching = False
        self._feed_checking = False
        self._fetch_worker: _FetchWorker | None = None
        self._feed_worker: _FeedCheckWorker | None = None
        self._closing = False

        self.setWindowTitle("KnowledgeHarvest · 知识收获")
        self.setMinimumSize(1120, 720)
        self.setWindowIcon(self._create_app_icon())
        self._build_ui()
        self._build_menus()
        self._restore_window_state()
        self._apply_theme()
        self._run_auto_archive()
        self._reload_all(select_default=True)

        auto_enabled = bool(self.settings.get("auto_collect", False))
        if auto_enabled:
            hour, minute = self._configured_collect_time()
            try:
                self.scheduler.start_daily(hour, minute)
            except Exception:
                LOGGER.exception("Could not start the collection scheduler")

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _create_app_icon(self) -> QIcon:
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(get_palette(self.dark).accent))
        painter.drawRoundedRect(4, 4, 56, 56, 16, 16)
        painter.setPen(QColor("#FFFFFF"))
        font = QFont("Microsoft YaHei UI", 26, QFont.Bold)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignCenter, "知")
        painter.end()
        return QIcon(pixmap)

    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("Central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.top_bar = QFrame()
        self.top_bar.setObjectName("TopBar")
        top_outer = QVBoxLayout(self.top_bar)
        top_outer.setContentsMargins(22, 12, 22, 10)
        top_outer.setSpacing(10)
        top_layout = QHBoxLayout()
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(12)
        top_outer.addLayout(top_layout)

        brand = QHBoxLayout()
        brand.setSpacing(11)
        badge = QLabel("知")
        badge.setObjectName("BrandBadge")
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(42, 42)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        brand_name = QLabel("KnowledgeHarvest")
        brand_name.setObjectName("BrandName")
        brand_tagline = QLabel("把读过的东西，变成自己的知识")
        brand_tagline.setObjectName("BrandTagline")
        brand_text.addWidget(brand_name)
        brand_text.addWidget(brand_tagline)
        brand.addWidget(badge)
        brand.addLayout(brand_text)
        brand_wrap = QWidget()
        brand_wrap.setObjectName("BrandWrap")
        brand_wrap.setLayout(brand)
        brand_wrap.setMinimumWidth(220)
        top_layout.addWidget(brand_wrap)

        self.paste_input = QLineEdit()
        self.paste_input.setObjectName("TopPasteInput")
        self.paste_input.setPlaceholderText(
            "把想收藏的文章、博客或论文链接粘贴到这里，点击右侧按钮自动提取正文..."
        )
        self.paste_input.setClearButtonEnabled(True)
        self.paste_input.setMinimumHeight(50)
        self.paste_input.setAccessibleName("粘贴网页链接")
        self.paste_input.returnPressed.connect(self._start_collect)
        top_layout.addWidget(self.paste_input, 1)

        self.collect_button = PrimaryPushButton()
        self.collect_button.setObjectName("CollectButton")
        self.collect_button.setText("立即收藏")
        self.collect_button.setIcon(FIF.ADD.icon())
        self.collect_button.setIconSize(QSize(17, 17))
        self.collect_button.setMinimumSize(154, 50)
        self.collect_button.setCursor(Qt.PointingHandCursor)
        self.collect_button.clicked.connect(self._start_collect)
        top_layout.addWidget(self.collect_button)

        self.manual_button = QPushButton("📋  粘贴全文入库")
        self.manual_button.setObjectName("ManualButton")
        self.manual_button.setCursor(Qt.PointingHandCursor)
        self.manual_button.setMinimumSize(154, 50)
        self.manual_button.setToolTip("遇到需要登录或加载较慢的网页时，直接粘贴标题和全文入库")
        self.manual_button.clicked.connect(self._open_manual_paste)
        top_layout.addWidget(self.manual_button)

        morning_band = QFrame()
        morning_band.setObjectName("MorningBand")
        morning_layout = QHBoxLayout(morning_band)
        morning_layout.setContentsMargins(13, 8, 13, 8)
        morning_layout.setSpacing(9)
        quote_mark = QLabel("“")
        quote_mark.setObjectName("QuoteMark")
        quote_mark.setFixedWidth(14)
        morning_layout.addWidget(quote_mark, 0, Qt.AlignVCenter)
        quote, author = quote_for_today()
        self.quote_label = QLabel(f"{quote}”")
        self.quote_label.setObjectName("DailyQuote")
        self.quote_label.setTextFormat(Qt.PlainText)
        self.quote_label.setToolTip(f"每日晨间哲思 · {author}")
        morning_layout.addWidget(self.quote_label, 1)
        self.quote_author_label = QLabel(f"—— {author}")
        self.quote_author_label.setObjectName("DailyQuoteAuthor")
        self.quote_author_label.setTextFormat(Qt.PlainText)
        morning_layout.addWidget(self.quote_author_label)
        morning_layout.addSpacing(12)
        self.energy_label = QLabel("今日晨间充电：已读 0 / 30 分钟")
        self.energy_label.setObjectName("EnergyLabel")
        self.energy_label.setTextFormat(Qt.PlainText)
        morning_layout.addWidget(self.energy_label)
        self.energy_bar = QProgressBar()
        self.energy_bar.setObjectName("EnergyBar")
        self.energy_bar.setRange(0, 300)
        self.energy_bar.setTextVisible(False)
        self.energy_bar.setFixedWidth(190)
        self.energy_bar.setToolTip("每点击一次“吸收完毕”，按文章字数与词数估算并累加晨间能量")
        morning_layout.addWidget(self.energy_bar)
        top_outer.addWidget(morning_band)
        root.addWidget(self.top_bar)

        workspace = QWidget()
        workspace.setObjectName("Workspace")
        work_layout = QHBoxLayout(workspace)
        work_layout.setContentsMargins(16, 16, 16, 16)
        work_layout.setSpacing(0)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setObjectName("MainSplitter")
        self.splitter.setHandleWidth(16)
        self.splitter.setChildrenCollapsible(False)

        self.sidebar = self._build_sidebar()
        self.list_panel = self._build_list_panel()
        self.reader_panel = self._build_reader_panel()
        self.splitter.addWidget(self.sidebar)
        self.splitter.addWidget(self.list_panel)
        self.splitter.addWidget(self.reader_panel)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setStretchFactor(2, 1)
        self.splitter.setSizes([222, 350, 840])
        work_layout.addWidget(self.splitter)
        root.addWidget(workspace, 1)

    def _build_sidebar(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("SidebarPanel")
        panel.setMinimumWidth(205)
        panel.setMaximumWidth(290)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(11, 14, 11, 13)
        layout.setSpacing(5)

        heading = QLabel("我的书架")
        heading.setObjectName("PanelEyebrow")
        layout.addWidget(heading)
        self.morning_entry = _MorningEntry()
        self.morning_entry.clicked.connect(self._on_nav_clicked)
        layout.addWidget(self.morning_entry)
        layout.addSpacing(6)

        nav_specs = [
            ("all", "▦", "全部收藏"),
            ("today", "◷", "今日新增"),
            ("unread", "○", "还没看"),
            ("starred", "★", "星标重点"),
            ("review", "↻", "温故知新"),
            ("archive", "▣", "历史资料库"),
        ]
        for key, glyph, text in nav_specs:
            initial = "随机" if key == "review" else ("" if key == "unread" else "0")
            button = _NavButton(key, glyph, text, initial)
            button.clicked.connect(self._on_nav_clicked)
            self.nav_buttons[key] = button
            layout.addWidget(button)
        layout.addSpacing(10)

        tag_heading = QLabel("按标签分类")
        tag_heading.setObjectName("PanelEyebrow")
        layout.addWidget(tag_heading)
        self.tags_host = QWidget()
        self.tags_host.setObjectName("TagsHost")
        self.tags_layout = QVBoxLayout(self.tags_host)
        self.tags_layout.setContentsMargins(0, 0, 0, 0)
        self.tags_layout.setSpacing(3)
        self.tags_scroll = QScrollArea()
        self.tags_scroll.setObjectName("TagsScroll")
        self.tags_scroll.setWidgetResizable(True)
        self.tags_scroll.setFrameShape(QFrame.NoFrame)
        self.tags_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tags_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.tags_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            " QScrollArea > QWidget > QWidget { background: transparent; }"
        )
        self.tags_scroll.setWidget(self.tags_host)
        layout.addWidget(self.tags_scroll, 1)

        tip = QFrame()
        tip.setObjectName("SidebarTip")
        tip_layout = QVBoxLayout(tip)
        tip_layout.setContentsMargins(12, 10, 12, 10)
        tip_layout.setSpacing(2)
        tip_title = QLabel("一个小习惯")
        tip_title.setObjectName("SidebarTipTitle")
        tip_body = QLabel("读完写两句，\n知识才会慢慢留下来。")
        tip_body.setObjectName("SidebarTipBody")
        tip_body.setWordWrap(True)
        tip_layout.addWidget(tip_title)
        tip_layout.addWidget(tip_body)
        layout.addWidget(tip)
        return panel

    def _build_list_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("ListPanel")
        panel.setMinimumWidth(315)
        panel.setMaximumWidth(520)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(15, 16, 11, 13)
        layout.setSpacing(11)

        header = QHBoxLayout()
        header.setContentsMargins(1, 0, 4, 0)
        self.list_heading = QLabel("全部收藏")
        self.list_heading.setObjectName("PanelTitle")
        self.list_count_label = QLabel("0 篇")
        self.list_count_label.setObjectName("PanelCount")
        header.addWidget(self.list_heading)
        header.addStretch(1)
        header.addWidget(self.list_count_label)
        layout.addLayout(header)

        quick_row = QHBoxLayout()
        quick_row.setContentsMargins(0, 0, 4, 0)
        quick_row.setSpacing(7)
        for mode, text in (("latest", "最新收藏"), ("unread", "还没看"), ("starred", "标为重点")):
            button = QPushButton(text)
            button.setObjectName("FilterChip")
            button.setProperty("active", False)
            button.setCursor(Qt.PointingHandCursor)
            button.setMinimumHeight(32)
            button.clicked.connect(lambda checked=False, value=mode: self._set_quick_mode(value))
            self.quick_buttons[mode] = button
            quick_row.addWidget(button)
        quick_row.addStretch(1)
        layout.addLayout(quick_row)

        self.list_scroll = QScrollArea()
        self.list_scroll.setObjectName("ListScroll")
        self.list_scroll.setWidgetResizable(True)
        self.list_scroll.setFrameShape(QFrame.NoFrame)
        self.list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_scroll.verticalScrollBar().setSingleStep(24)
        self.list_host = QWidget()
        self.list_host.setObjectName("ListHost")
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 4, 2)
        self.list_layout.setSpacing(9)
        self.list_layout.setAlignment(Qt.AlignTop)
        self.list_scroll.setWidget(self.list_host)
        layout.addWidget(self.list_scroll, 1)
        return panel

    def _build_reader_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("ReaderPanel")
        panel.setMinimumWidth(470)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.reader_stack = QStackedWidget()
        self.reader_stack.setObjectName("ReaderStack")

        empty = QWidget()
        empty.setObjectName("ReaderEmpty")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(50, 40, 50, 40)
        empty_layout.setSpacing(10)
        empty_layout.addStretch(1)
        mark = QLabel("读")
        mark.setObjectName("ReaderEmptyMark")
        mark.setAlignment(Qt.AlignCenter)
        mark.setFixedSize(72, 72)
        empty_layout.addWidget(mark, 0, Qt.AlignHCenter)
        empty_title = QLabel("选一篇收藏，安静地读一会儿")
        empty_title.setObjectName("ReaderEmptyTitle")
        empty_title.setAlignment(Qt.AlignCenter)
        empty_title.setWordWrap(True)
        empty_body = QLabel(
            "文章正文、你的思考笔记，以及值得重新对照的旧收藏，都会在这里出现。"
        )
        empty_body.setObjectName("ReaderEmptyBody")
        empty_body.setAlignment(Qt.AlignCenter)
        empty_body.setWordWrap(True)
        empty_body.setMaximumWidth(430)
        empty_layout.addWidget(empty_title)
        empty_layout.addWidget(empty_body, 0, Qt.AlignHCenter)
        empty_layout.addStretch(1)
        self.reader_stack.addWidget(empty)

        reader = QWidget()
        reader.setObjectName("ReaderContent")
        reader_layout = QVBoxLayout(reader)
        reader_layout.setContentsMargins(22, 14, 22, 16)
        reader_layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(7)
        self.reader_context = QLabel("正在阅读")
        self.reader_context.setObjectName("ReaderContext")
        toolbar.addWidget(self.reader_context)
        toolbar.addStretch(1)

        self.star_button = PushButton()
        self.star_button.setObjectName("ReaderAction")
        self.star_button.setText("标为重点")
        self.star_button.setIcon(FIF.HEART.icon())
        self.star_button.setIconSize(QSize(15, 15))
        self.star_button.setCursor(Qt.PointingHandCursor)
        self.star_button.clicked.connect(self._toggle_star)
        toolbar.addWidget(self.star_button)

        self.read_button = PushButton()
        self.read_button.setObjectName("ReaderAction")
        self.read_button.setText("标为已读")
        self.read_button.setIcon(FIF.VIEW.icon())
        self.read_button.setIconSize(QSize(15, 15))
        self.read_button.setCursor(Qt.PointingHandCursor)
        self.read_button.clicked.connect(self._toggle_read)
        toolbar.addWidget(self.read_button)

        self.export_button = PushButton()
        self.export_button.setObjectName("ReaderAction")
        self.export_button.setText("导出笔记文件")
        self.export_button.setIcon(FIF.SAVE.icon())
        self.export_button.setIconSize(QSize(15, 15))
        self.export_button.setCursor(Qt.PointingHandCursor)
        self.export_button.clicked.connect(self._export_current)
        toolbar.addWidget(self.export_button)

        self.delete_button = PushButton()
        self.delete_button.setObjectName("ReaderActionDanger")
        self.delete_button.setText("删除")
        self.delete_button.setIcon(FIF.DELETE.icon())
        self.delete_button.setIconSize(QSize(15, 15))
        self.delete_button.setCursor(Qt.PointingHandCursor)
        self.delete_button.clicked.connect(self._delete_current)
        toolbar.addWidget(self.delete_button)
        reader_layout.addLayout(toolbar)

        self.reader_splitter = QSplitter(Qt.Vertical)
        self.reader_splitter.setObjectName("ReaderSplitter")
        self.reader_splitter.setHandleWidth(8)
        self.reader_splitter.setChildrenCollapsible(False)

        self.article_wrap = _CenteredArticleWrap()
        self.article_view = self.article_wrap.article_view
        self.reader_splitter.addWidget(self.article_wrap)

        notes_panel = QFrame()
        notes_panel.setObjectName("NotesPanel")
        notes_panel.setMinimumHeight(190)
        notes_layout = QVBoxLayout(notes_panel)
        notes_layout.setContentsMargins(16, 11, 16, 12)
        notes_layout.setSpacing(7)

        notes_header = QHBoxLayout()
        notes_title = QLabel("我的思考笔记")
        notes_title.setObjectName("NotesTitle")
        self.note_status_label = QLabel("写下的内容会自动保存")
        self.note_status_label.setObjectName("NotesStatus")
        notes_header.addWidget(notes_title)
        notes_header.addStretch(1)
        notes_header.addWidget(self.note_status_label)
        notes_layout.addLayout(notes_header)

        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setObjectName("NotesEdit")
        self.notes_edit.setPlaceholderText("写下你的理解，以后复习和导出时会自动保留")
        self.notes_edit.setMinimumHeight(54)
        self.notes_edit.setMaximumHeight(68)
        self.notes_edit.setTabChangesFocus(True)
        self.notes_edit.textChanged.connect(self._on_notes_changed)
        notes_layout.addWidget(self.notes_edit)

        related_header = QHBoxLayout()
        related_title = QLabel("历史相关笔记推荐")
        related_title.setObjectName("RelatedHeading")
        self.related_hint = QLabel("从旧收藏里自动找到")
        self.related_hint.setObjectName("RelatedHint")
        related_header.addWidget(related_title)
        related_header.addStretch(1)
        related_header.addWidget(self.related_hint)
        notes_layout.addLayout(related_header)

        self.related_host = QWidget()
        self.related_host.setObjectName("RelatedHost")
        self.related_layout = QHBoxLayout(self.related_host)
        self.related_layout.setContentsMargins(0, 0, 0, 0)
        self.related_layout.setSpacing(8)
        notes_layout.addWidget(self.related_host)
        self.reader_splitter.addWidget(notes_panel)
        self.reader_splitter.setStretchFactor(0, 1)
        self.reader_splitter.setStretchFactor(1, 0)
        self.reader_splitter.setSizes([440, 215])
        reader_layout.addWidget(self.reader_splitter, 1)

        absorb_bar = QFrame()
        absorb_bar.setObjectName("AbsorbBar")
        absorb_layout = QHBoxLayout(absorb_bar)
        absorb_layout.setContentsMargins(14, 8, 10, 8)
        absorb_layout.setSpacing(10)
        self.absorb_hint = QLabel("读完这一篇后，点一下，把专注时间存进今天。")
        self.absorb_hint.setObjectName("AbsorbHint")
        self.absorb_hint.setTextFormat(Qt.PlainText)
        absorb_layout.addWidget(self.absorb_hint, 1)
        self.absorb_button = QPushButton("⚡ 吸收完毕 (+能量)")
        self.absorb_button.setObjectName("AbsorbButton")
        self.absorb_button.setCursor(Qt.PointingHandCursor)
        self.absorb_button.setMinimumHeight(40)
        self.absorb_button.clicked.connect(self._absorb_current)
        absorb_layout.addWidget(self.absorb_button)
        reader_layout.addWidget(absorb_bar)

        self.reader_stack.addWidget(reader)
        self.reader_stack.setCurrentIndex(0)
        layout.addWidget(self.reader_stack)

        self.notes_timer = QTimer(self)
        self.notes_timer.setSingleShot(True)
        self.notes_timer.setInterval(650)
        self.notes_timer.timeout.connect(self._autosave_notes)
        return panel

    def _build_menus(self) -> None:
        bar = self.menuBar()
        bar.setNativeMenuBar(False)

        file_menu = bar.addMenu("文件")
        self._add_action(file_menu, "新建网页收藏", self._focus_paste, "Ctrl+N")
        self._add_action(file_menu, "导入本地网页/文本", self._import_local_files)
        file_menu.addSeparator()
        self._add_action(file_menu, "导出全部为笔记文件", self._export_all)
        self._add_action(file_menu, "备份我的知识库", self._backup_database)
        file_menu.addSeparator()
        self._add_action(file_menu, "退出", self.close)

        auto_menu = bar.addMenu("自动收集")
        self._add_action(auto_menu, "管理常看网站", self._manage_sources)
        self.check_action = self._add_action(
            auto_menu, "立即检查网站更新", self._check_feeds
        )
        auto_menu.addSeparator()
        self.auto_action = QAction(self)
        auto_enabled = bool(self.settings.get("auto_collect", False))
        self.auto_action.setCheckable(True)
        self.auto_action.setChecked(auto_enabled)
        self.auto_action.setText("暂停每日自动收集" if auto_enabled else "开启每日自动收集")
        self.auto_action.toggled.connect(self._toggle_daily_collect)
        auto_menu.addAction(self.auto_action)

        compound_menu = bar.addMenu("知识复利")
        self._add_action(compound_menu, "全库秒搜", self._show_search, "Ctrl+K")
        self._add_action(
            compound_menu, "今日“温故知新”复习弹窗", self._show_review_dialog
        )
        self._add_action(compound_menu, "清理重复收藏", self._cleanup_duplicates)

        view_menu = bar.addMenu("外观")
        self.theme_action = self._add_action(
            view_menu, "切换深色/浅色主题", self._toggle_theme
        )
        self.sidebar_action = QAction("显示左侧书架栏", self)
        self.sidebar_action.setCheckable(True)
        sidebar_visible = bool(self.settings.get("sidebar_visible", True))
        self.sidebar_action.setChecked(sidebar_visible)
        self.sidebar_action.setText("隐藏左侧书架栏" if sidebar_visible else "显示左侧书架栏")
        self.sidebar_action.toggled.connect(self._toggle_sidebar)
        view_menu.addAction(self.sidebar_action)

        help_menu = bar.addMenu("帮助")
        self._add_action(help_menu, "30秒快速上手指南", self._show_guide, "F1")
        self._add_action(help_menu, "关于软件", self._show_about)

    def _add_action(
        self,
        menu,
        text: str,
        slot,
        shortcut: str | None = None,
    ) -> QAction:
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    def _restore_window_state(self) -> None:
        geometry = self.settings.get("window_geometry", "")
        restored = False
        if isinstance(geometry, str) and geometry:
            try:
                restored = self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))
            except Exception:
                restored = False
        if not restored:
            self.resize(1440, 900)

        visible = bool(self.settings.get("sidebar_visible", True))
        self.sidebar_action.blockSignals(True)
        self.sidebar_action.setChecked(visible)
        self.sidebar_action.blockSignals(False)
        self.sidebar.setVisible(visible)

    # ------------------------------------------------------------------
    # Theme and feedback
    # ------------------------------------------------------------------
    def _apply_theme(self) -> None:
        palette = get_palette(self.dark)
        setTheme(Theme.DARK if self.dark else Theme.LIGHT)
        setThemeColor(palette.accent, save=False)
        self.setStyleSheet(self._build_style())

    def _build_style(self) -> str:
        return build_main_stylesheet(self.dark)

    def _toast(self, kind: str, title: str, content: str = "", duration: int = 3200) -> None:
        """Show a small non-blocking message; never expose a traceback to the user."""

        try:
            method = getattr(InfoBar, kind, InfoBar.info)
            method(
                title=title,
                content=content,
                orient=Qt.Horizontal,
                isClosable=True,
                position=InfoBarPosition.BOTTOM_RIGHT,
                duration=duration,
                parent=self,
            )
        except Exception:
            LOGGER.exception("Could not display message bar")

    # ------------------------------------------------------------------
    # Navigation and list rendering
    # ------------------------------------------------------------------
    def _clear_layout(self, layout, keep_last_spacer: bool = False) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def _source_category_map(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for source in self.sources.load():
            category = str(source.get("category") or "").strip()
            if not category:
                continue
            name = str(source.get("name") or "").strip()
            url = str(source.get("url") or "").strip()
            if name:
                mapping[name.casefold()] = category
            if url:
                mapping[url.casefold()] = category
        return mapping

    def _run_auto_archive(self) -> int:
        """Move only ordinary pushed items older than seven unread days into the archive."""

        try:
            source_names = [
                str(source.get("name") or "")
                for source in self.sources.load()
                if source.get("name")
            ]
            return self.db.archive_stale_unread(days=7, source_names=source_names)
        except Exception:
            LOGGER.exception("Automatic archive failed")
            return 0

    def _update_sidebar(self) -> None:
        counts = self.db.counts()
        self.morning_plan = self.briefing.get_or_create_plan(
            source_categories=self._source_category_map()
        )
        self.morning_energy_minutes = self.db.daily_energy_minutes()
        self.morning_energy_ids = self.db.daily_energy_article_ids()
        if self.morning_entry is not None:
            self.morning_entry.set_summary(
                len(self.morning_plan),
                sum(float(item.get("planned_minutes") or 0) for item in self.morning_plan),
                self.morning_energy_minutes,
            )
            self.morning_entry.set_selected(self.active_category == "morning")
        self._update_energy_ui()
        for key in ("all", "today", "starred"):
            if key in self.nav_buttons:
                self.nav_buttons[key].set_count(counts.get(key, 0))
        if "unread" in self.nav_buttons:
            # No unread count badge: reading is an invitation, not a debt.
            self.nav_buttons["unread"].set_count("")
        if "archive" in self.nav_buttons:
            self.nav_buttons["archive"].set_count(counts.get("archive", 0) or "")
        for key, button in self.nav_buttons.items():
            if key == "review":
                selected = self.active_category == "review"
            else:
                selected = self.active_category == key and not self.active_tag
            button.set_selected(selected)

        old_keys = list(self.tag_buttons)
        self._clear_layout(self.tags_layout)
        self.tag_buttons.clear()
        tags = self.db.list_tags()
        if not tags:
            empty = QLabel("收藏几篇文章后，\n这里会出现方便查找的标签。")
            empty.setObjectName("TagEmpty")
            empty.setWordWrap(True)
            empty.setContentsMargins(12, 5, 8, 5)
            self.tags_layout.addWidget(empty)
        for tag in tags:
            name = tag["name"]
            key = f"tag:{name}"
            button = _NavButton(key, "#", name, str(tag["count"]))
            button.set_selected(self.active_category == "tag" and self.active_tag == name)
            button.clicked.connect(self._on_nav_clicked)
            self.tag_buttons[key] = button
            self.tags_layout.addWidget(button)

    def _update_energy_ui(self) -> None:
        energy = float(self.morning_energy_minutes or 0)
        self.energy_label.setText(
            f"今日晨间充电：已读 {format_minutes(energy)} / 30 分钟"
        )
        self.energy_bar.setValue(max(0, min(300, int(round(energy * 10)))))
        self.energy_bar.setProperty("complete", energy >= 30.0)
        _repolish(self.energy_bar)
        if self.morning_entry is not None:
            self.morning_entry.set_summary(
                len(self.morning_plan),
                sum(float(item.get("planned_minutes") or 0) for item in self.morning_plan),
                energy,
            )

    def _on_nav_clicked(self, key: str) -> None:
        if key == "review":
            self._activate_review_article(
                self.engine.pick_review(exclude_id=self.selected_id)
            )
            return
        if key.startswith("tag:"):
            self._set_category("tag", tag=key[4:])
            return
        self._set_category(key)

    def _set_category(self, category: str, tag: str | None = None) -> None:
        if not self._flush_notes():
            self._toast(
                "warning",
                "笔记暂时还没保存好",
                "请稍等片刻再切换分类，刚才写下的内容还留在编辑框里。",
            )
            return
        self.active_category = category
        self.active_tag = tag if category == "tag" else None
        self.review_article_id = None
        if category == "unread":
            self.quick_mode = "unread"
        elif category == "starred":
            self.quick_mode = "starred"
        elif category == "morning":
            self.quick_mode = ""
        elif category == "archive":
            self.quick_mode = ""
        else:
            self.quick_mode = "latest"
        self._reload_all()
        ids = {int(row["id"]) for row in self.current_rows}
        if self.current_rows and self.selected_id not in ids:
            first_id = int(self.current_rows[0]["id"])
            self._select_article(first_id, flush=False)

    def _set_quick_mode(self, mode: str) -> None:
        if mode == "unread":
            self._set_category("unread")
        elif mode == "starred":
            self._set_category("starred")
        else:
            self._set_category("all")

    def _reload_all(self, select_default: bool = False) -> None:
        self._update_sidebar()
        self._rebuild_list()
        if select_default and self.current_rows and self.current_article is None:
            self._select_article(int(self.current_rows[0]["id"]), flush=False)

    def _rebuild_list(self) -> None:
        scroll_value = self.list_scroll.verticalScrollBar().value()
        self._clear_layout(self.list_layout)
        self.cards_by_id.clear()
        self.current_rows = []

        self.morning_energy_ids = self.db.daily_energy_article_ids()
        if self.active_category == "morning":
            rows = self.briefing.get_or_create_plan(
                source_categories=self._source_category_map()
            )
            self.morning_plan = rows
            for row in rows:
                row["_morning_done"] = int(row["id"]) in self.morning_energy_ids
            heading = "今日晨间 30 分钟"
        elif self.active_category == "archive":
            rows = self.db.list_articles("archive")
            heading = "历史资料库"
        elif self.active_category == "review":
            row = self.db.get_article(self.review_article_id) if self.review_article_id else None
            rows = [row] if row else []
            heading = "今日温故知新"
        elif self.active_category == "tag" and self.active_tag:
            rows = self.db.list_articles("tag", tag=self.active_tag)
            heading = f"# {self.active_tag}"
        else:
            category = self.active_category if self.active_category in {"all", "today", "unread", "starred"} else "all"
            rows = self.db.list_articles(category)
            heading = {
                "all": "全部收藏",
                "today": "今日新增",
                "unread": "还没看的",
                "starred": "星标重点",
            }.get(category, "全部收藏")

        self.current_rows = rows
        self.list_heading.setText(heading)
        if self.active_category == "morning" and rows:
            planned = sum(float(row.get("planned_minutes") or 0) for row in rows)
            if self.morning_energy_minutes >= 30.0:
                self.list_count_label.setText("今日圆满完成 ✓")
            else:
                self.list_count_label.setText(f"今日精选 · 约 {format_minutes(planned)} 分钟")
        elif self.active_category == "unread":
            self.list_count_label.setText("慢慢看，不着急")
        elif self.active_category == "archive":
            self.list_count_label.setText(f"{len(rows)} 篇旧资料")
        else:
            self.list_count_label.setText(f"{len(rows)} 篇")
        self._update_quick_buttons()

        if not rows:
            counts = self.db.counts()
            if counts["all"] == 0:
                self.list_layout.addWidget(self._build_global_empty())
            else:
                self.list_layout.addWidget(self._build_filtered_empty())
            return

        for row in rows:
            card = _ArticleCard(row)
            card.set_selected(int(row["id"]) == self.selected_id)
            card.clicked.connect(self._on_card_clicked)
            self.cards_by_id[int(row["id"])] = card
            self.list_layout.addWidget(card)
        self.list_layout.addStretch(1)
        QTimer.singleShot(0, lambda: self.list_scroll.verticalScrollBar().setValue(scroll_value))

    def _update_quick_buttons(self) -> None:
        if self.active_category in {"all", "today", "tag"}:
            active_mode = "latest"
        elif self.active_category in {"unread", "starred"}:
            active_mode = self.active_category
        else:
            active_mode = ""
        for mode, button in self.quick_buttons.items():
            button.setProperty("active", mode == active_mode)
            _repolish(button)

    def _build_global_empty(self) -> QWidget:
        card = QFrame()
        card.setObjectName("ListEmptyCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 34, 24, 34)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignCenter)
        mark = QLabel("✦")
        mark.setObjectName("ListEmptyMark")
        mark.setAlignment(Qt.AlignCenter)
        title = QLabel("书架还是空的")
        title.setObjectName("ListEmptyTitle")
        title.setAlignment(Qt.AlignCenter)
        body = QLabel("还没有收藏任何学习资料，试着在上方粘贴第一个网页链接吧！")
        body.setObjectName("ListEmptyBody")
        body.setAlignment(Qt.AlignCenter)
        body.setWordWrap(True)
        sample_button = QPushButton("一键导入 2 篇示例文章体验")
        sample_button.setObjectName("EmptyPrimary")
        sample_button.setCursor(Qt.PointingHandCursor)
        sample_button.clicked.connect(self._import_samples)
        layout.addWidget(mark)
        layout.addWidget(title)
        layout.addWidget(body)
        layout.addSpacing(4)
        layout.addWidget(sample_button, 0, Qt.AlignHCenter)
        return card

    def _build_filtered_empty(self) -> QWidget:
        card = QFrame()
        card.setObjectName("ListEmptyCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 32, 24, 32)
        layout.setSpacing(9)
        layout.setAlignment(Qt.AlignCenter)
        mark = QLabel("○")
        mark.setObjectName("ListEmptyMark")
        mark.setAlignment(Qt.AlignCenter)
        title = QLabel("这里暂时没有内容")
        title.setObjectName("ListEmptyTitle")
        title.setAlignment(Qt.AlignCenter)
        if self.active_category == "unread":
            body_text = "书架里的文章都已经读过了，做得很棒。"
        elif self.active_category == "starred":
            body_text = "还没有标为重点的文章。阅读时点一下“标为重点”，重要内容就不会丢。"
        elif self.active_category == "today":
            body_text = "今天还没有新增收藏，去粘贴一篇想读的文章吧。"
        elif self.active_category == "tag":
            body_text = "这个标签下暂时没有文章。"
        elif self.active_category == "morning":
            body_text = "今天暂时没有新的精选内容。昨天没读完的文章已经安静留在书架里，不需要补作业。"
        elif self.active_category == "archive":
            body_text = "还没有需要归档的旧推送。日常书架会一直保持清爽。"
        else:
            body_text = "换个筛选条件看看吧。"
        body = QLabel(body_text)
        body.setObjectName("ListEmptyBody")
        body.setAlignment(Qt.AlignCenter)
        body.setWordWrap(True)
        show_all = QPushButton("回到今日书架" if self.active_category == "archive" else "查看全部收藏")
        show_all.setObjectName("EmptyLink")
        show_all.setCursor(Qt.PointingHandCursor)
        show_all.clicked.connect(lambda: self._set_category("all"))
        layout.addWidget(mark)
        layout.addWidget(title)
        layout.addWidget(body)
        layout.addWidget(show_all, 0, Qt.AlignHCenter)
        return card

    def _import_samples(self) -> None:
        inserted, total = self.db.seed_samples()
        self._flush_notes()
        self.active_category = "all"
        self.active_tag = None
        self.quick_mode = "latest"
        self.review_article_id = None
        self._reload_all()
        if self.current_rows:
            target_id = int(self.current_rows[0]["id"])
            self._select_article(target_id, flush=False)
        if total:
            self._toast(
                "success",
                "示例文章已经放进书架",
                f"已准备好 {total} 篇完整示例，可以直接阅读、写笔记或试试导出。",
            )

    def _on_card_clicked(self, article_id: int) -> None:
        self._select_article(article_id)

    # ------------------------------------------------------------------
    # Reader, notes and related knowledge
    # ------------------------------------------------------------------
    def _select_article(self, article_id: int, flush: bool = True) -> None:
        if self.current_article and int(self.current_article["id"]) == int(article_id):
            for card_id, card in self.cards_by_id.items():
                card.set_selected(card_id == int(article_id))
            return
        if flush:
            if not self._flush_notes():
                self._toast(
                    "warning",
                    "笔记暂时还没保存好",
                    "请稍等片刻再切换文章，刚才写下的内容还留在编辑框里。",
                )
                return
        article = self.db.get_article(int(article_id))
        if not article:
            return
        self.current_article = article
        self.selected_id = int(article["id"])
        self.morning_energy_minutes = self.db.daily_energy_minutes()
        self.morning_energy_ids = self.db.daily_energy_article_ids()
        self._energy_celebrated = self.morning_energy_minutes >= 30.0
        self._update_energy_ui()
        for card_id, card in self.cards_by_id.items():
            card.set_selected(card_id == self.selected_id)
            if card_id == self.selected_id:
                self.list_scroll.ensureWidgetVisible(card, 0, 36)
        self._render_article(article)
        self._load_notes(article)
        self._refresh_related()
        self.reader_stack.setCurrentIndex(1)
        self.article_view.verticalScrollBar().setValue(0)

    def _render_article(self, article: dict[str, Any]) -> None:
        p = get_palette(self.dark)
        text, muted, accent, border = p.text, p.muted, p.accent, p.border
        title = html.escape(article.get("title") or "未命名文章")
        meta_bits = [html.escape(article.get("source") or "未注明来源")]
        if article.get("author"):
            meta_bits.append(html.escape(str(article["author"])))
        if article.get("published_at"):
            meta_bits.append("发布于 " + html.escape(_friendly_date(str(article["published_at"]))))
        meta_bits.append("收藏于 " + html.escape(_format_collected(str(article.get("collected_at") or ""))))
        meta_line = "　·　".join(meta_bits)
        tag_html = ""
        if article.get("tags"):
            tag_html = (
                f'<span style="color:{accent}; font-size:12px;">'
                + "　".join(f"# {html.escape(tag)}" for tag in article["tags"])
                + "</span>"
            )
        body = _content_to_html(article.get("content") or "", self.dark)
        document = f"""
        <html><head><style>
            body {{
                color: {text}; background-color: {p.card};
                font-family: Georgia, "Microsoft YaHei UI", "KaiTi";
            }}
            p {{ color: {text}; font-size: 16px; line-height: 185%; }}
            h1, h2, h3, h4 {{
                color: {text}; font-family: Georgia, "Microsoft YaHei UI";
            }}
            blockquote {{ color: {muted}; }}
            a {{ color: {accent}; }}
        </style></head><body>
            <h1 style="font-family: Georgia, 'Microsoft YaHei UI'; font-size:27px; font-weight:700; line-height:142%; margin: 4px 0 12px 0;">{title}</h1>
            <p style="color:{muted}; font-size:12px; margin: 0 0 8px 0;">{meta_line}</p>
            {f'<p style="margin: 0 0 10px 0;">{tag_html}</p>' if tag_html else ''}
            <p style="color:{border}; font-size:8px; margin: 0 0 18px 0;">━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━</p>
            {body}
        </body></html>
        """
        self.article_view.setHtml(document)
        self.reader_context.setText("正在阅读")
        self._update_reader_buttons()

    def _update_reader_buttons(self) -> None:
        if not self.current_article:
            return
        if self.current_article.get("is_starred"):
            self.star_button.setText("已标为重点")
        else:
            self.star_button.setText("标为重点")
        if self.current_article.get("is_read"):
            self.read_button.setText("标为未读")
        else:
            self.read_button.setText("标为已读")
        self._update_absorb_action()

    def _update_absorb_action(self) -> None:
        if not self.current_article:
            self.absorb_button.setEnabled(False)
            self.absorb_button.setText("⚡ 吸收完毕 (+能量)")
            self.absorb_hint.setText("读完这一篇后，点一下，把专注时间存进今天。")
            return
        article_id = int(self.current_article["id"])
        estimated = estimate_reading_minutes(self.current_article.get("content") or "")
        if article_id in self.morning_energy_ids:
            self.absorb_button.setText("✓ 今日已吸收")
            self.absorb_button.setEnabled(False)
            self.absorb_hint.setText(
                f"这一篇已经为今天的晨间充电贡献了约 {format_minutes(estimated)} 分钟。"
            )
        else:
            self.absorb_button.setText("⚡ 吸收完毕 (+能量)")
            self.absorb_button.setEnabled(True)
            self.absorb_hint.setText(
                f"读完这一篇后点一下，预计为今天增加 {format_minutes(estimated)} 分钟能量。"
            )

    def _absorb_current(self) -> None:
        if not self.current_article:
            return
        if not self._flush_notes():
            self._toast(
                "warning",
                "笔记暂时还没保存好",
                "请稍等片刻再点“吸收完毕”，刚才写下的内容还留在编辑框里。",
            )
            return
        article_id = int(self.current_article["id"])
        previous_total = float(self.morning_energy_minutes or 0)
        try:
            result = self.db.absorb_article(article_id)
        except Exception:
            LOGGER.exception("Could not absorb article %s", article_id)
            self._toast("warning", "这次能量还没有记上", "请稍后再点一次。")
            return
        self.current_article["is_read"] = True
        self.current_article["reading_status"] = 1
        self.morning_energy_minutes = float(result["total_minutes"])
        if result["added"]:
            self.morning_energy_ids.add(article_id)
        self._update_reader_buttons()
        self._reload_all()
        crossed_finish = previous_total < 30.0 <= self.morning_energy_minutes
        if crossed_finish:
            self._energy_celebrated = True
            self._toast(
                "success",
                "今天的 30 分钟晨间充电完成了 ☀",
                "温柔地祝贺你：今天的专注额度已经圆满。合上页面，带着清醒去过接下来的生活吧，明天晨间再见。",
                duration=8200,
            )
        elif result["added"]:
            self._toast(
                "success",
                f"吸收完成，+{format_minutes(float(result['minutes']))} 分钟能量",
                f"今日晨间充电：已读 {format_minutes(self.morning_energy_minutes)} / 30 分钟。",
                duration=3600,
            )
        else:
            self._toast(
                "info",
                "今天已经吸收过这一篇了",
                f"今日已积累 {format_minutes(self.morning_energy_minutes)} / 30 分钟。",
                duration=2600,
            )

    def _load_notes(self, article: dict[str, Any]) -> None:
        self.notes_timer.stop()
        self._loading_notes = True
        self.notes_edit.setPlainText(article.get("notes") or "")
        self._loading_notes = False
        self._note_dirty = False
        self.note_status_label.setText(
            "已自动保存" if (article.get("notes") or "").strip() else "写下的内容会自动保存"
        )

    def _on_notes_changed(self) -> None:
        if self._loading_notes or not self.current_article:
            return
        self._note_dirty = True
        self.note_status_label.setText("正在记下…")
        self.notes_timer.start()

    def _autosave_notes(self) -> None:
        if self._flush_notes():
            self._refresh_related()

    def _flush_notes(self) -> bool:
        if not self.current_article or not self._note_dirty:
            return True
        article_id = int(self.current_article["id"])
        text = self.notes_edit.toPlainText()
        try:
            self.db.save_notes(article_id, text)
        except Exception:
            LOGGER.exception("Could not save notes for article %s", article_id)
            self.note_status_label.setText("暂时没保存上，稍后会自动重试")
            if not self._closing:
                self.notes_timer.start(2000)
            return False
        self.notes_timer.stop()
        self._note_dirty = False
        self.current_article["notes"] = text
        self.note_status_label.setText("已自动保存")
        return True

    def _refresh_related(self) -> None:
        self._clear_layout(self.related_layout)
        self.related_cards.clear()
        if not self.current_article:
            return
        try:
            related = self.engine.related_articles(int(self.current_article["id"]), limit=3)
        except Exception:
            LOGGER.exception("Could not calculate related articles")
            related = []
        if not related:
            empty = QLabel("等你写下更多理解，或者收藏更多文章后，这里会出现值得对照的旧笔记。")
            empty.setObjectName("RelatedEmpty")
            empty.setWordWrap(True)
            self.related_layout.addWidget(empty)
            self.related_hint.setText("还没有找到相近的旧收藏")
            return
        self.related_hint.setText(f"从旧收藏里找到了 {len(related)} 篇")
        for item in related:
            card = _RelatedCard(item)
            card.clicked.connect(self._open_related)
            self.related_cards.append(card)
            self.related_layout.addWidget(card)

    def _open_related(self, article_id: int) -> None:
        self._open_article_anywhere(article_id)

    def _open_article_anywhere(self, article_id: int) -> None:
        if not self._flush_notes():
            self._toast(
                "warning",
                "笔记暂时还没保存好",
                "请稍等片刻再打开另一篇，刚才写下的内容还留在编辑框里。",
            )
            return
        target = self.db.get_article(int(article_id))
        if not target:
            self._toast("info", "这篇收藏已经不在了", "书架已经为你刷新。", duration=2400)
            self._reload_all()
            return
        self.active_category = "archive" if target.get("is_archived") else "all"
        self.active_tag = None
        self.quick_mode = "" if self.active_category == "archive" else "latest"
        self.review_article_id = None
        self._reload_all()
        self._select_article(int(article_id), flush=False)

    def _toggle_star(self) -> None:
        if not self.current_article:
            return
        new_value = not bool(self.current_article.get("is_starred"))
        article_id = int(self.current_article["id"])
        try:
            self.db.set_starred(article_id, new_value)
        except Exception:
            LOGGER.exception("Could not change starred state")
            self._toast("warning", "暂时没能修改", "请稍后再点一次。")
            return
        self.current_article["is_starred"] = new_value
        self._update_reader_buttons()
        self._reload_all()
        self._toast(
            "success" if new_value else "info",
            "已标为重点" if new_value else "已取消重点",
            "以后可以在左侧“星标重点”里快速找到它。" if new_value else "",
            duration=2200,
        )

    def _toggle_read(self) -> None:
        if not self.current_article:
            return
        new_value = not bool(self.current_article.get("is_read"))
        article_id = int(self.current_article["id"])
        try:
            self.db.set_read(article_id, new_value)
        except Exception:
            LOGGER.exception("Could not change reading state")
            self._toast("warning", "暂时没能修改", "请稍后再点一次。")
            return
        self.current_article["is_read"] = new_value
        self.current_article["reading_status"] = int(new_value)
        self._update_reader_buttons()
        self._reload_all()
        self._toast(
            "success",
            "已标为已读" if new_value else "已改回还没看",
            "" if new_value else "它已经回到“还没看”列表。",
            duration=2200,
        )

    def _delete_current(self) -> None:
        if not self.current_article:
            return
        article_id = int(self.current_article["id"])
        title = self.current_article.get("title") or "这篇收藏"
        answer = QMessageBox.question(
            self,
            "移除这篇收藏",
            f"确定要移除《{_shorten(title, 38)}》吗？\n\n"
            "文章和思考笔记会一起从书架中移除，此操作无法撤销。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.notes_timer.stop()
        self._note_dirty = False
        try:
            removed = self.db.delete_article(article_id)
        except Exception:
            LOGGER.exception("Could not delete article %s", article_id)
            self._toast("warning", "暂时没能移除", "知识库现在可能正忙，请稍后再试一次。")
            return
        if not removed:
            self._toast("warning", "这篇收藏已经不在了", "列表已经为你刷新。")
        self.current_article = None
        self.selected_id = None
        if self.active_category == "review":
            self.review_article_id = None
        self.reader_stack.setCurrentIndex(0)
        self._reload_all()
        if self.current_rows:
            self._select_article(int(self.current_rows[0]["id"]), flush=False)
        self._toast("success", "已从书架移除", "如果这是误操作，可以从以前导出的笔记文件找回内容。")

    # ------------------------------------------------------------------
    # Collection and imports
    # ------------------------------------------------------------------
    def _open_manual_paste(self) -> None:
        dialog = ManualPasteDialog(self.dark, self)
        if dialog.exec() != QDialog.Accepted:
            return
        payload = dialog.article_data()
        if not payload:
            return
        try:
            article_id, created = self.db.upsert_article(payload)
        except Exception:
            LOGGER.exception("Could not save manually pasted article")
            self._toast(
                "warning",
                "全文还没有存入书架",
                "请检查标题和正文是否完整，然后再试一次。",
            )
            return
        if created:
            self.briefing.reset_plan()
        self._open_article_anywhere(article_id)
        if created:
            self._toast(
                "success",
                "全文已存入知识库！",
                f"《{_shorten(payload['title'], 28)}》已经放进书架，可以开始阅读了。",
                duration=3600,
            )
        else:
            self._toast(
                "info",
                "这篇全文已经在书架里了",
                "没有重复保存，已经直接为你打开。",
                duration=2800,
            )

    def _set_fetching_ui(self, active: bool) -> None:
        self._fetching = active
        self.collect_button.setEnabled(not active)
        self.collect_button.setText(
            "正在帮你过滤广告并提取正文..." if active else "立即收藏"
        )

    def _start_collect(self) -> None:
        if self._fetching:
            return
        raw = self.paste_input.text().strip()
        try:
            link = self.fetcher.normalize_user_link(raw)
        except FriendlyFetchError as error:
            self._toast("warning", "还没有开始收藏", error.user_message)
            self.paste_input.setFocus()
            return
        existing = self.db.get_article_by_url(link)
        if existing:
            self.paste_input.clear()
            self._open_article_anywhere(int(existing["id"]))
            self._toast(
                "info",
                "这篇已经在书架里了",
                "没有重复收藏，已经直接为你打开。",
                duration=2600,
            )
            return

        self._set_fetching_ui(True)
        worker = _FetchWorker(self.fetcher, link)
        worker.signals.finished.connect(self._on_fetch_finished)
        worker.signals.failed.connect(self._on_fetch_failed)
        self._fetch_worker = worker
        self.pool.start(worker)

    @Slot(object)
    def _on_fetch_finished(self, result: FetchResult) -> None:
        self._fetch_worker = None
        self._set_fetching_ui(False)
        try:
            article_id, created = self.db.upsert_article(result.to_article())
        except Exception:
            LOGGER.exception("Could not save fetched article")
            self._toast(
                "error",
                "这次没能存入书架",
                "刚才提取到了正文，但本地保存没有完成，请再试一次。",
            )
            return
        self.paste_input.clear()
        if created:
            self.briefing.reset_plan()
        self._open_article_anywhere(article_id)
        if created:
            self._toast(
                "success",
                "已存入知识库！",
                f"《{_shorten(result.title, 28)}》已经放进书架，可以开始阅读了。",
            )
        else:
            self._toast("info", "这篇已经在书架里了", "已经直接为你打开原来的收藏。")

    @Slot(str)
    def _on_fetch_failed(self, message: str) -> None:
        self._fetch_worker = None
        self._set_fetching_ui(False)
        self._toast("warning", "这次没能收藏", message, duration=4800)
        self.paste_input.setFocus()
        self.paste_input.selectAll()

    def _finish_feed_check(self) -> None:
        self._feed_worker = None
        self._feed_checking = False
        self.check_action.setEnabled(True)
        self.check_action.setText("立即检查网站更新")

    @Slot()
    def _check_feeds(self) -> None:
        if self._feed_checking:
            self._toast("info", "正在检查中", "上一次检查还没有结束，请稍等片刻。", duration=2200)
            return
        all_sources = self.sources.load()
        enabled = [source for source in all_sources if source.get("enabled", True)]
        if not enabled:
            self._toast(
                "info",
                "还没有可以检查的常看网站",
                "请先在“自动收集 → 管理常看网站”里添加或开启一个网站。",
                duration=4200,
            )
            return
        self._feed_checking = True
        self.check_action.setEnabled(False)
        self.check_action.setText("正在检查常看网站…")
        worker = _FeedCheckWorker(
            self.fetcher,
            enabled,
            self.db.all_urls(),
        )
        worker.signals.finished.connect(self._on_feeds_finished)
        self._feed_worker = worker
        self.pool.start(worker)

    @Slot(object)
    def _on_feeds_finished(self, batches: object) -> None:
        self._finish_feed_check()
        if self._closing:
            return
        batch_list = [batch for batch in (batches or []) if isinstance(batch, FeedBatch)]
        new_ids: list[int] = []
        errors: list[str] = []
        for batch in batch_list:
            if batch.error:
                errors.append(f"{batch.source_name}：{batch.error}")
            for result in batch.results:
                try:
                    payload = result.to_article()
                    tags = list(payload.get("tags") or [])
                    if batch.category and batch.category not in tags:
                        tags.append(batch.category)
                    if tags:
                        payload["tags"] = tags
                    article_id, created = self.db.upsert_article(payload)
                except Exception:
                    LOGGER.exception("Could not save an article returned by a feed")
                    errors.append(f"{batch.source_name}：有一篇新内容没能保存")
                    continue
                if created:
                    new_ids.append(article_id)

        if new_ids:
            self._flush_notes()
            self._run_auto_archive()
            self.briefing.reset_plan()
            if self.current_article is None:
                self._open_article_anywhere(new_ids[0])
            else:
                self._reload_all()
            message = f"新收藏了 {len(new_ids)} 篇文章，已经放进书架。"
            if errors:
                message += f" 另有 {len(errors)} 个网站这次没读取成功。"
            self._toast("success", "常看网站带回了新内容", message, duration=4200)
            return

        if errors:
            detail = errors[0]
            if len(errors) > 1:
                detail += f"；另外还有 {len(errors) - 1} 个网站暂时无法读取"
            self._toast("warning", "这次没检查完", detail, duration=4800)
        else:
            self._toast(
                "info",
                "常看网站都看过了",
                "暂时没有发现新内容，下次有新文章时会自动带回来。",
                duration=3000,
            )

    def _import_local_files(self) -> None:
        start_dir = str(Path.home() / "Documents")
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "导入本地网页或文本",
            start_dir,
            "网页和文本 (*.html *.htm *.txt *.md);;所有文件 (*.*)",
        )
        if not files:
            return
        imported: list[int] = []
        skipped = 0
        failed = 0
        for file_name in files:
            try:
                result = self.fetcher.extract_local_file(file_name)
                payload = result.to_article()
                payload["tags"] = ["本地导入"]
                article_id, created = self.db.upsert_article(payload)
                if created:
                    imported.append(article_id)
                else:
                    skipped += 1
            except (FriendlyFetchError, ValueError, OSError):
                LOGGER.warning("Could not import local file %s", file_name, exc_info=True)
                failed += 1
        if imported:
            self.briefing.reset_plan()
            self._open_article_anywhere(imported[0])
            detail = f"已导入 {len(imported)} 篇"
            if skipped:
                detail += f"，跳过 {skipped} 篇重复内容"
            if failed:
                detail += f"，{failed} 个文件无法读取"
            self._toast("success", "本地内容已放进书架", detail + "。", duration=3800)
        elif skipped and not failed:
            self._toast("info", "这些内容已经在书架里了", "没有重复导入。")
        else:
            self._toast(
                "warning",
                "这次没有导入成功",
                "请确认选择的是文本、Markdown 或网页文件，并且文件里包含正文。",
            )

    # ------------------------------------------------------------------
    # Automatic collection
    # ------------------------------------------------------------------
    def _configured_collect_time(self) -> tuple[int, int]:
        raw = str(self.settings.get("auto_collect_time", "09:00") or "09:00")
        match = re.match(r"^(\d{1,2}):(\d{2})$", raw.strip())
        if not match:
            return 9, 0
        hour, minute = int(match.group(1)), int(match.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return 9, 0
        return hour, minute

    def _toggle_daily_collect(self, checked: bool) -> None:
        if checked:
            hour, minute = self._configured_collect_time()
            try:
                self.scheduler.start_daily(hour, minute)
            except Exception:
                LOGGER.exception("Could not enable daily collection")
                self.auto_action.blockSignals(True)
                self.auto_action.setChecked(False)
                self.auto_action.blockSignals(False)
                self._toast("warning", "暂时没能开启自动收集", "请稍后再试一次。")
                return
            self.settings.set("auto_collect", True)
            self.auto_action.setText("暂停每日自动收集")
            self._toast(
                "success",
                "每日自动收集已开启",
                f"软件会在每天 {hour:02d}:{minute:02d} 替你检查常看网站。",
            )
        else:
            self.scheduler.pause()
            self.settings.set("auto_collect", False)
            self.auto_action.setText("开启每日自动收集")
            self._toast("info", "每日自动收集已暂停", "你仍然可以随时手动点击“立即检查网站更新”。")

    @Slot(str)
    def _on_scheduler_request(self, reason: str) -> None:
        if self._closing:
            return
        if not bool(self.settings.get("auto_collect", False)):
            return
        self._check_feeds()

    def _manage_sources(self) -> None:
        dialog = SourceDialog(self.sources.load(), self.dark, self)

        def save_sources(updated: list[dict[str, Any]]) -> None:
            try:
                self.sources.save(updated)
            except OSError:
                LOGGER.exception("Could not save sources")
                self._toast("warning", "常看网站没有保存成功", "请检查配置文件夹是否可写后再试。")
                return
            enabled_count = sum(1 for item in updated if item.get("enabled", True))
            self._toast(
                "success",
                "常看网站已更新",
                f"现在共有 {len(updated)} 个网站，其中 {enabled_count} 个会自动检查。",
            )

        dialog.sourcesSaved.connect(save_sources)
        dialog.exec()

    # ------------------------------------------------------------------
    # Exports, backup, search, review and maintenance
    # ------------------------------------------------------------------
    def _resolve_export_dir(self) -> Path:
        raw = str(self.settings.get("export_dir", "exports") or "exports")
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.root_dir / path
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    def _export_current(self) -> None:
        if not self.current_article:
            return
        if not self._flush_notes():
            self._toast("warning", "笔记还没有保存好", "请稍后再点一次导出。")
            return
        try:
            target = self.engine.export_article(
                int(self.current_article["id"]), self._resolve_export_dir()
            )
        except Exception:
            LOGGER.exception("Could not export current article")
            self._toast(
                "warning",
                "导出没有完成",
                "请确认导出文件夹可以正常写入，然后再试一次。",
            )
            return
        self._toast(
            "success",
            "笔记文件已导出",
            f"文件名：{_shorten(target.name, 46)}",
            duration=3800,
        )

    def _export_all(self) -> None:
        if self.db.counts()["all"] == 0:
            self._toast("info", "书架还是空的", "先收藏或导入几篇文章，再一起导出吧。")
            return
        self._flush_notes()
        start_dir = str(self._resolve_export_dir())
        folder = QFileDialog.getExistingDirectory(
            self,
            "选择导出笔记文件的位置",
            start_dir,
            QFileDialog.ShowDirsOnly,
        )
        if not folder:
            return
        self.settings.set("export_dir", folder)
        try:
            exported, directory, errors = self.engine.export_all(folder)
        except Exception:
            LOGGER.exception("Could not export all articles")
            self._toast(
                "warning",
                "批量导出没有完成",
                "请确认这个文件夹可以正常写入，然后再试一次。",
            )
            return
        if exported == 0:
            self._toast("warning", "没有导出成功", "请换一个可以写入的文件夹再试。")
            return
        detail = f"已把 {exported} 篇收藏导出到“{directory.name}”文件夹。"
        if errors:
            detail += f" 有 {len(errors)} 篇没能写入。"
        self._toast("success", "全部笔记文件已导出", detail, duration=4300)

    def _backup_database(self) -> None:
        backup_dir = self.root_dir / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = backup_dir / f"知识库备份_{stamp}.khbackup"
        target, _ = QFileDialog.getSaveFileName(
            self,
            "备份我的知识库",
            str(default_name),
            "知识库备份 (*.khbackup);;所有文件 (*.*)",
        )
        if not target:
            return
        target_path = Path(target)
        if not target_path.suffix:
            target_path = target_path.with_suffix(".khbackup")
        self._flush_notes()
        try:
            saved = self.db.backup(target_path)
        except Exception:
            LOGGER.exception("Could not back up database")
            self._toast(
                "warning",
                "知识库没有备份成功",
                "请换一个可以写入的位置，并确认文件没有被其他程序占用。",
            )
            return
        self._toast(
            "success",
            "我的知识库已备份",
            f"备份文件：{saved.name}。把它放到安全的位置保存即可。",
            duration=4200,
        )

    def _show_search(self) -> None:
        self._flush_notes()
        dialog = SearchModal(self.db, self.dark, self)
        if dialog.exec() == QDialog.Accepted and dialog.selected_article_id is not None:
            self._open_article_anywhere(dialog.selected_article_id)

    def _activate_review_article(self, article: dict[str, Any] | None) -> None:
        if not article:
            self._toast(
                "info",
                "还没有可以复习的收藏",
                "先放几篇文章进书架，温故知新就会开始工作。",
            )
            return
        if not self._flush_notes():
            self._toast(
                "warning",
                "笔记暂时还没保存好",
                "请稍等片刻再开始复习，刚才写下的内容还留在编辑框里。",
            )
            return
        self.active_category = "review"
        self.active_tag = None
        self.quick_mode = ""
        self.review_article_id = int(article["id"])
        self._reload_all()
        self._select_article(int(article["id"]), flush=False)

    def _show_review_dialog(self) -> None:
        article = self.engine.pick_review(exclude_id=self.selected_id)
        if not article:
            self._toast(
                "info",
                "还没有可以复习的收藏",
                "先放几篇文章进书架，温故知新就会开始工作。",
            )
            return
        dialog = ReviewDialog(article, self.dark, self)
        if dialog.exec() == QDialog.Accepted:
            self._activate_review_article(article)

    def _cleanup_duplicates(self) -> None:
        try:
            groups = self.engine.find_duplicate_groups()
        except Exception:
            LOGGER.exception("Could not scan for duplicates")
            self._toast("warning", "暂时没法检查重复收藏", "请稍后再试一次。")
            return
        if not groups:
            self._toast(
                "success",
                "书架很整洁",
                "没有发现内容或标题重复的收藏。",
                duration=2800,
            )
            return
        extra_count = sum(len(group["duplicates"]) for group in groups)
        answer = QMessageBox.question(
            self,
            "清理重复收藏",
            f"发现 {len(groups)} 组相似收藏，共有 {extra_count} 篇是重复的。\n\n"
            "每组会保留资料最完整的一篇（星标、思考笔记和较长正文优先），"
            "其余重复项会从书架中移除。\n\n是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        if not self._flush_notes():
            self._toast(
                "warning",
                "笔记暂时还没保存好",
                "请稍等片刻再清理，刚才写下的内容还留在编辑框里。",
            )
            return
        try:
            removed = self.engine.remove_duplicates(groups)
        except Exception:
            LOGGER.exception("Could not remove duplicates")
            self._toast("warning", "重复收藏没有清理完成", "请稍后再试一次。")
            return
        if self.selected_id is not None and self.db.get_article(self.selected_id) is None:
            self.notes_timer.stop()
            self._note_dirty = False
            self.current_article = None
            self.selected_id = None
            self.reader_stack.setCurrentIndex(0)
        self._reload_all()
        if self.current_article is None and self.current_rows:
            self._select_article(int(self.current_rows[0]["id"]), flush=False)
        self._toast(
            "success",
            "重复收藏已整理好",
            f"移除了 {removed} 篇重复项，保留的都是每组里更完整的一篇。",
        )

    # ------------------------------------------------------------------
    # Menus: appearance and help
    # ------------------------------------------------------------------
    def _toggle_theme(self) -> None:
        self.dark = not self.dark
        self.settings.set("theme", "dark" if self.dark else "light")
        self._apply_theme()
        if self.current_article:
            self._render_article(self.current_article)

    def _toggle_sidebar(self, checked: bool) -> None:
        self.sidebar.setVisible(bool(checked))
        self.settings.set("sidebar_visible", bool(checked))
        if checked:
            self.sidebar_action.setText("隐藏左侧书架栏")
        else:
            self.sidebar_action.setText("显示左侧书架栏")
        self.update()

    def _focus_paste(self) -> None:
        self.paste_input.setFocus()
        self.paste_input.selectAll()

    def _show_guide(self) -> None:
        GuideDialog(self.dark, self).exec()

    def _show_about(self) -> None:
        total = self.db.counts()["all"]
        QMessageBox.about(
            self,
            "关于 KnowledgeHarvest",
            "<h3>KnowledgeHarvest · 知识收获</h3>"
            "<p>一款把“收藏、阅读、思考、复习”连成闭环的个人学习工具。</p>"
            f"<p>当前书架里有 <b>{total}</b> 篇收藏。</p>"
            "<p>你的文章、标签和思考笔记都保存在这台电脑上；"
            "网络只用于读取你主动收藏或加入常看列表的公开网页内容。</p>"
            "<p style='color:#738095'>版本 1.0 · 为 Windows 11 桌面体验设计</p>",
        )

    # ------------------------------------------------------------------
    # Window lifecycle
    # ------------------------------------------------------------------
    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        self._flush_notes()
        geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self.settings.update(
            {
                "theme": "dark" if self.dark else "light",
                "sidebar_visible": self.sidebar.isVisible(),
                "window_geometry": geometry,
            }
        )
        try:
            self.scheduler.shutdown()
        except Exception:
            LOGGER.exception("Could not stop scheduler cleanly")
        super().closeEvent(event)
