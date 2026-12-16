"""Ctrl+K 全库秒搜弹窗。"""

from __future__ import annotations

import html
from datetime import datetime

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QAbstractItemView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.database import Database
from ui.theme import get_palette


class _SearchSignals(QObject):
    finished = Signal(str, object)


class _ElidedLabel(QLabel):
    """A one-line label that adds an ellipsis instead of cutting text abruptly."""

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setTextFormat(Qt.PlainText)

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        width = max(0, self.width() - 2)
        self.setText(self.fontMetrics().elidedText(self._full_text, Qt.ElideRight, width))


class _SearchWorker(QRunnable):
    def __init__(self, database: Database, query: str, request_id: str):
        super().__init__()
        self.database = database
        self.query = query
        self.request_id = request_id
        self.signals = _SearchSignals()

    @Slot()
    def run(self) -> None:
        try:
            results = self.database.search(self.query, limit=40)
        except Exception:
            results = []
        self.signals.finished.emit(self.request_id, results)


class SearchModal(QDialog):
    """A frameless quick-search dialog that searches without blocking the UI."""

    def __init__(
        self,
        database: Database,
        dark: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.database = database
        self.dark = dark
        self.selected_article_id: int | None = None
        self._request_counter = 0
        self._active_request = ""
        self._worker_refs: dict[str, _SearchWorker] = {}

        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(760, 620)
        self.setMinimumSize(620, 480)
        self._build_ui()
        self._apply_style()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 22, 22, 22)
        self.card = QFrame(self)
        self.card.setObjectName("SearchCard")
        outer.addWidget(self.card)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(14)

        heading_row = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("全库秒搜")
        title.setObjectName("SearchTitle")
        subtitle = QLabel("标题、正文和你的思考笔记，都能一起找到")
        subtitle.setObjectName("SearchSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        heading_row.addLayout(title_box, 1)
        close_button = QPushButton("×")
        close_button.setObjectName("SearchClose")
        close_button.setFixedSize(36, 36)
        close_button.setCursor(Qt.PointingHandCursor)
        close_button.clicked.connect(self.reject)
        heading_row.addWidget(close_button, 0, Qt.AlignTop)
        layout.addLayout(heading_row)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText("输入一个关键词，比如：学习方法、人工智能、读书笔记…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumHeight(52)
        self.search_input.textChanged.connect(self._on_query_changed)
        self.search_input.returnPressed.connect(self._open_first_or_current)
        layout.addWidget(self.search_input)

        self.result_list = QListWidget()
        self.result_list.setObjectName("SearchResults")
        self.result_list.setFrameShape(QFrame.NoFrame)
        self.result_list.setSpacing(7)
        self.result_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.result_list.itemClicked.connect(self._open_item)
        self.result_list.itemDoubleClicked.connect(self._open_item)
        layout.addWidget(self.result_list, 1)

        self.empty_label = QLabel()
        self.empty_label.setObjectName("SearchEmpty")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setMinimumHeight(280)
        self.empty_label.setText("输入关键词后，结果会马上出现在这里。\n\n试试搜索文章标题、某句话，或者你以前写下的想法。")
        layout.addWidget(self.empty_label, 1)
        self.result_list.hide()

        footer = QHBoxLayout()
        self.status_label = QLabel("按 Enter 打开第一条结果　·　Esc 关闭")
        self.status_label.setObjectName("SearchFooter")
        footer.addWidget(self.status_label, 1)
        layout.addLayout(footer)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(170)
        self._debounce.timeout.connect(self._start_search)

    def _apply_style(self) -> None:
        palette = get_palette(self.dark)
        card = palette.card
        surface = palette.surface
        border = palette.border
        text = palette.text
        muted = palette.muted
        accent = palette.accent
        hover = palette.surface_hover
        self.setStyleSheet(
            f"""
            #SearchCard {{
                background: {card};
                border: 1px solid {border};
                border-radius: 22px;
            }}
            #SearchTitle {{
                color: {text};
                font-size: 22px;
                font-weight: 700;
            }}
            #SearchSubtitle, #SearchFooter {{
                color: {muted};
                font-size: 13px;
            }}
            #SearchClose {{
                color: {muted};
                background: transparent;
                border: none;
                border-radius: 18px;
                font-size: 24px;
                padding-bottom: 3px;
            }}
            #SearchClose:hover {{
                color: {text};
                background: {surface};
            }}
            #SearchInput {{
                color: {text};
                background: {surface};
                border: 2px solid {border};
                border-radius: 14px;
                padding: 0 18px;
                font-size: 16px;
                selection-background-color: {accent};
            }}
            #SearchInput:focus {{
                border: 2px solid {accent};
            }}
            #SearchResults {{
                color: {text};
                background: transparent;
                outline: none;
            }}
            #SearchResults::item {{
                background: {surface};
                border: 1px solid {border};
                border-radius: 13px;
                padding: 0;
                margin: 0;
            }}
            #SearchResults::item:hover, #SearchResults::item:selected {{
                background: {hover};
                border: 1px solid {accent};
            }}
            #SearchResultTitle {{
                color: {text};
                font-size: 15px;
                font-weight: 650;
                background: transparent;
            }}
            #SearchResultMeta {{
                color: {accent};
                font-size: 12px;
                background: transparent;
            }}
            #SearchResultSnippet {{
                color: {muted};
                font-size: 13px;
                background: transparent;
            }}
            #SearchEmpty {{
                color: {muted};
                font-size: 14px;
                background: transparent;
            }}
            """
        )

    def showEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None:
            center = parent.geometry().center()
            self.move(center.x() - self.width() // 2, center.y() - self.height() // 2)
        QTimer.singleShot(30, self.search_input.setFocus)
        QTimer.singleShot(30, self.search_input.selectAll)

    def paintEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(5, 12, 20, 88 if not self.dark else 130))
        painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 24, 24)
        painter.end()
        super().paintEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        if event.key() in {Qt.Key_Down, Qt.Key_Up} and self.result_list.count():
            current = self.result_list.currentRow()
            if event.key() == Qt.Key_Down:
                current = max(0, current + 1)
            else:
                current = max(0, current - 1)
            self.result_list.setCurrentRow(current)
            return
        super().keyPressEvent(event)

    def _on_query_changed(self, text: str) -> None:
        query = text.strip()
        self._debounce.stop()
        if not query:
            self._active_request = ""
            self.result_list.clear()
            self.result_list.hide()
            self.empty_label.setText(
                "输入关键词后，结果会马上出现在这里。\n\n"
                "试试搜索文章标题、某句话，或者你以前写下的想法。"
            )
            self.empty_label.show()
            self.status_label.setText("按 Enter 打开第一条结果　·　Esc 关闭")
            return
        self.status_label.setText("正在全库查找…")
        self._debounce.start()

    def _start_search(self) -> None:
        query = self.search_input.text().strip()
        if not query:
            return
        self._request_counter += 1
        request_id = str(self._request_counter)
        self._active_request = request_id
        worker = _SearchWorker(self.database, query, request_id)
        worker.signals.finished.connect(self._on_results)
        self._worker_refs[request_id] = worker
        self.status_label.setText("正在全库查找…")
        QThreadPool.globalInstance().start(worker)

    @Slot(str, object)
    def _on_results(self, request_id: str, results: object) -> None:
        self._worker_refs.pop(request_id, None)
        if request_id != self._active_request:
            return
        rows = list(results or [])
        self.result_list.clear()
        if not rows:
            self.result_list.hide()
            self.empty_label.setText("没有找到相关内容。\n\n换一个更短的关键词，或者试试文章里出现过的词。")
            self.empty_label.show()
            self.status_label.setText("没有找到结果　·　Esc 关闭")
            return
        self.empty_label.hide()
        self.result_list.show()
        for row in rows:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, int(row["id"]))
            item.setSizeHint(self._result_item_size())
            self.result_list.addItem(item)
            self.result_list.setItemWidget(item, self._build_result_widget(row))
        self.result_list.setCurrentRow(0)
        self.status_label.setText(f"找到 {len(rows)} 篇相关内容　·　点击或按 Enter 打开")

    def _result_item_size(self):  # type: ignore[no-untyped-def]
        from PySide6.QtCore import QSize

        return QSize(100, 104)

    def _build_result_widget(self, row: dict) -> QWidget:
        widget = QWidget()
        widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(16, 12, 16, 11)
        layout.setSpacing(4)
        title = _ElidedLabel(row.get("title") or "未命名文章")
        title.setObjectName("SearchResultTitle")
        title.setToolTip(row.get("title") or "")
        meta = QLabel(
            f"{row.get('source') or '未注明来源'}　·　{str(row.get('collected_at') or '')[:10]}"
            + ("　·　重点" if row.get("is_starred") else "")
            + ("　·　还没看" if not row.get("is_read") else "")
        )
        meta.setObjectName("SearchResultMeta")
        snippet = _ElidedLabel(row.get("snippet") or "")
        snippet.setObjectName("SearchResultSnippet")
        snippet.setToolTip(row.get("snippet") or "")
        layout.addWidget(title)
        layout.addWidget(meta)
        layout.addWidget(snippet)
        return widget

    def _open_first_or_current(self) -> None:
        if not self.result_list.count():
            return
        item = self.result_list.currentItem() or self.result_list.item(0)
        self._open_item(item)

    def _open_item(self, item: QListWidgetItem) -> None:
        article_id = item.data(Qt.UserRole)
        if article_id is None:
            return
        self.selected_article_id = int(article_id)
        self.accept()
